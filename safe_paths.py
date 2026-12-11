"""Directory-anchored file operations for MiniFTP."""

import os
import secrets
import stat
import tempfile
from pathlib import Path
from typing import BinaryIO


class UnsafePathError(OSError):
    """Raised when a path escapes its authorized directory."""


class DirectoryAnchor:
    """Keep child file operations relative to a validated directory handle."""

    def __init__(self, path: Path) -> None:
        self.configured_path = path.absolute()
        self.path = path
        self._fd: int | None = None

    @property
    def descriptor_relative(self) -> bool:
        return self._fd is not None

    def __enter__(self) -> "DirectoryAnchor":
        if self.configured_path.is_symlink():
            raise OSError("authorized directory cannot be a symbolic link")
        resolved = self.configured_path.resolve(strict=True)
        if resolved != self.configured_path or not resolved.is_dir():
            raise OSError("authorized directory resolves outside its configured path")
        self.path = resolved

        supported = (
            hasattr(os, "O_DIRECTORY")
            and hasattr(os, "O_NOFOLLOW")
            and os.open in os.supports_dir_fd
            and os.stat in os.supports_dir_fd
            and os.listdir in os.supports_fd
            and os.unlink in os.supports_dir_fd
            and os.link in os.supports_dir_fd
            and os.replace in os.supports_dir_fd
        )
        if supported:
            parent_path = self.configured_path.parent
            parent_fd = os.open(
                parent_path,
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
            )
            try:
                root_name = self.configured_path.name
                before = os.stat(
                    root_name,
                    dir_fd=parent_fd,
                    follow_symlinks=False,
                )
                if not stat.S_ISDIR(before.st_mode) or stat.S_ISLNK(before.st_mode):
                    raise UnsafePathError("authorized path is not a direct directory")
                self._fd = os.open(
                    root_name,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                    dir_fd=parent_fd,
                )
                opened = os.fstat(self._fd)
                current = os.stat(
                    root_name,
                    dir_fd=parent_fd,
                    follow_symlinks=False,
                )
                if (
                    not stat.S_ISDIR(opened.st_mode)
                    or not os.path.samestat(opened, before)
                    or not os.path.samestat(opened, current)
                ):
                    raise UnsafePathError(
                        "authorized directory changed during validation"
                    )
            except Exception:
                self.close()
                raise
            finally:
                os.close(parent_fd)
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()

    def close(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None

    def names(self) -> list[str]:
        if self._fd is not None:
            return os.listdir(self._fd)
        return os.listdir(self.path)

    def stat_child(self, name: str) -> os.stat_result:
        if self._fd is not None:
            return os.stat(name, dir_fd=self._fd, follow_symlinks=False)
        return os.stat(self.path / name, follow_symlinks=False)

    def child_path(self, name: str) -> Path:
        return self.path / name

    def open_regular_file(self, name: str) -> tuple[BinaryIO, int]:
        if self._fd is not None:
            flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | os.O_NOFOLLOW
            descriptor = os.open(name, flags, dir_fd=self._fd)
            try:
                opened = os.fstat(descriptor)
                entry = self.stat_child(name)
                if (
                    not stat.S_ISREG(opened.st_mode)
                    or stat.S_ISLNK(entry.st_mode)
                    or not os.path.samestat(opened, entry)
                ):
                    raise UnsafePathError("file is not a regular direct child")
                return os.fdopen(descriptor, "rb"), opened.st_size
            except Exception:
                os.close(descriptor)
                raise

        child = self.path / name
        if child.is_symlink():
            raise UnsafePathError("symbolic links are not allowed")
        resolved = child.resolve(strict=True)
        if resolved != child.absolute() or resolved.parent != self.path:
            raise UnsafePathError("file resolves outside its authorized directory")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
        flags |= getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(child, flags)
        try:
            opened = os.fstat(descriptor)
            entry = os.stat(child, follow_symlinks=False)
            if (
                not stat.S_ISREG(opened.st_mode)
                or stat.S_ISLNK(entry.st_mode)
                or not os.path.samestat(opened, entry)
            ):
                raise UnsafePathError("file changed during validation")
            return os.fdopen(descriptor, "rb"), opened.st_size
        except Exception:
            os.close(descriptor)
            raise

    def create_temporary_file(self) -> tuple[int, str]:
        if self._fd is not None:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
            for _ in range(10):
                name = f".miniftp-{secrets.token_hex(12)}.part"
                try:
                    return os.open(name, flags, 0o600, dir_fd=self._fd), name
                except FileExistsError:
                    continue
            raise FileExistsError("unable to allocate a unique temporary file")

        descriptor, name = tempfile.mkstemp(
            prefix=".miniftp-", suffix=".part", dir=self.path
        )
        temporary = Path(name)
        if temporary.resolve(strict=True).parent != self.path:
            os.close(descriptor)
            try:
                temporary.unlink()
            except OSError:
                pass
            raise OSError("temporary file resolves outside its authorized directory")
        return descriptor, temporary.name

    def publish(self, temporary_name: str, target_name: str, replace: bool) -> None:
        if self._fd is not None:
            if replace:
                os.replace(
                    temporary_name,
                    target_name,
                    src_dir_fd=self._fd,
                    dst_dir_fd=self._fd,
                )
            else:
                os.link(
                    temporary_name,
                    target_name,
                    src_dir_fd=self._fd,
                    dst_dir_fd=self._fd,
                    follow_symlinks=False,
                )
                os.unlink(temporary_name, dir_fd=self._fd)
            return

        temporary = self.path / temporary_name
        target = self.path / target_name
        if replace:
            os.replace(temporary, target)
        else:
            os.link(temporary, target, follow_symlinks=False)
            temporary.unlink()

    def unlink(self, name: str) -> None:
        if self._fd is not None:
            os.unlink(name, dir_fd=self._fd)
        else:
            (self.path / name).unlink()
