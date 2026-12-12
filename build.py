"""Build an installable ZIP, including source and offline tests."""

from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


def build():
    root = Path(__file__).resolve().parent
    output = root.parent / "dist" / "astrbot_plugin_exloli.zip"
    output.parent.mkdir(exist_ok=True)
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        archive.writestr("astrbot_plugin_exloli/", b"")
        for path in sorted(root.rglob("*")):
            if not path.is_file() or any(
                part.startswith(".") or part == "__pycache__"
                for part in path.relative_to(root).parts
            ):
                continue
            if path.suffix == ".pyc":
                continue
            archive.write(path, "astrbot_plugin_exloli/" + path.relative_to(root).as_posix())
    return output


if __name__ == "__main__":
    print(build())
