"""Atomic state and verified PDF library; AGPL-3.0-or-later."""

import asyncio
import hashlib
import json
import os
import shutil
import tempfile
from io import BytesIO
from pathlib import Path

import pikepdf
from PIL import Image, ImageFilter


def atomic_json(path: Path, value):
    fd, name = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


class State:
    def __init__(self, path: Path):
        self.path = path
        self.value = (
            json.loads(path.read_text("utf-8")) if path.exists() else {"targets": [], "seen": {}}
        )
        if not isinstance(self.value.get("targets"), list) or not isinstance(
            self.value.get("seen"), dict
        ):
            raise ValueError("订阅数据损坏，请备份后修复 state.json")

    def save(self):
        atomic_json(self.path, self.value)


async def blocking(func, *args):
    task = asyncio.create_task(asyncio.to_thread(func, *args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        if not task.cancelled():
            task.exception()
        raise


def export_pdf(images, target, user_password, owner_password):
    with pikepdf.new() as output:
        for raw in images:
            with Image.open(BytesIO(raw)) as image:
                with image.convert("RGB") as converted:
                    plain = BytesIO()
                    converted.save(plain, format="PDF")
            plain.seek(0)
            with pikepdf.open(plain) as page:
                output.pages.extend(page.pages)
        output.save(target, encryption=pikepdf.Encryption(user=user_password, owner=owner_password))


def valid_pdf(path, password, pages=None):
    try:
        with pikepdf.open(path, password=password, attempt_recovery=False) as pdf:
            return (
                pdf.is_encrypted
                and len(pdf.pages) > 0
                and (pages is None or len(pdf.pages) == pages)
            )
    except Exception:
        return False


def blur(raw):
    with Image.open(BytesIO(raw)) as image:
        image = image.convert("RGB").filter(ImageFilter.GaussianBlur(10))
        out = BytesIO()
        image.save(out, "JPEG")
        return out.getvalue()


def read_info(folder):
    path = folder / "info.json"
    if path.is_symlink():
        return None
    try:
        info = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(info, dict) or type(info.get("pages")) is not int or info["pages"] < 1:
        return None
    return info


class Library:
    def __init__(self, root: Path, translations: Path):
        self.root = root
        root.mkdir(exist_ok=True)
        self.translations = json.loads(translations.read_text("utf-8"))

    def listing(self):
        result = []
        for folder in sorted(self.root.iterdir(), key=lambda p: p.name):
            if folder.is_dir() and folder.name.isdigit() and not folder.is_symlink():
                info = read_info(folder)
                if info:
                    info["id"] = folder.name
                    result.append(info)
        return result

    def folder(self, gid):
        if not str(gid).isascii() or not str(gid).isdigit():
            raise ValueError("画廊编号无效")
        path = self.root / str(gid)
        if path.is_symlink() or path.resolve().parent != self.root.resolve():
            raise ValueError("缓存路径无效")
        return path

    def delete(self, gid):
        folder = self.folder(gid)
        if folder.exists():
            shutil.rmtree(folder)

    def translate(self, tags):
        result = {}
        for key, values in tags.items():
            namespace = next(
                (v for v in self.translations.get("data", []) if v.get("namespace") == key), {}
            )
            result[namespace.get("frontMatters", {}).get("name", key)] = [
                namespace.get("data", {}).get(v, {}).get("name", v) for v in values
            ]
        return result

    async def prepare(self, client, comic, owner_password):
        folder = self.folder(comic["id"])
        output = folder / (str(comic["id"]) + ".pdf")
        fingerprint = hashlib.sha256(owner_password.encode()).hexdigest()
        info = read_info(folder)
        if (
            info
            and not output.is_symlink()
            and output.is_file()
            and str(info.get("id")) == folder.name
            and info.get("link") == comic["link"]
            and info.get("pages") == comic.get("pages")
            and info.get("owner_fingerprint") == fingerprint
            and await blocking(valid_pdf, output, folder.name, info["pages"])
        ):
            return info, output
        comic, links = await client.detail(comic)
        staging = Path(tempfile.mkdtemp(prefix=".download-", dir=self.root))
        try:
            # Bound image concurrency and retain file-backed images instead of an unbounded batch.
            jobs = enumerate(links)

            async def download():
                for index, link in jobs:
                    raw = await client.picture(link)
                    await blocking((staging / f"{index:05d}.image").write_bytes, raw)

            tasks = [asyncio.create_task(download()) for _ in range(min(4, len(links)))]
            try:
                await asyncio.gather(*tasks)
            finally:
                for task in tasks:
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

            def generate():
                export_pdf(
                    (p.read_bytes() for p in sorted(staging.glob("*.image"))),
                    staging / output.name,
                    str(comic["id"]),
                    owner_password,
                )

            await blocking(generate)
            if not await blocking(
                valid_pdf, staging / output.name, str(comic["id"]), comic["pages"]
            ):
                raise ValueError("PDF 完整性校验失败")
            if comic.get("cover"):
                try:
                    raw = await client.image(comic["cover"])
                    await blocking((staging / "cover.jpg").write_bytes, await blocking(blur, raw))
                except http_error_types():
                    pass
            comic["tags_translated"] = self.translate(comic.get("tags", {}))
            # Keep a fingerprint rather than the configured owner password in metadata.
            comic["owner_fingerprint"] = fingerprint

            def publish():
                atomic_json(staging / "info.json", comic)
                for image in staging.glob("*.image"):
                    image.unlink()
                if not folder.exists():
                    os.replace(staging, folder)
                    return
                backup = staging.with_name(".previous-" + staging.name)
                os.replace(folder, backup)
                try:
                    os.replace(staging, folder)
                except OSError:
                    os.replace(backup, folder)
                    raise
                shutil.rmtree(backup)

            await blocking(publish)
            return comic, output
        finally:
            if staging.exists():
                await blocking(shutil.rmtree, staging)


def http_error_types():
    import httpx

    return (httpx.HTTPError, OSError, ValueError)
