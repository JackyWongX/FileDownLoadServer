import os
import urllib.parse
from pathlib import Path
from datetime import datetime
from typing import Optional

from fastapi import FastAPI, Request, HTTPException, UploadFile, File, Form
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.templating import Jinja2Templates

BASE_DIR = Path(__file__).parent.resolve()
DOWNLOAD_DIR = (BASE_DIR / "download").resolve()

# 确保下载目录存在
DOWNLOAD_DIR.mkdir(exist_ok=True)

app = FastAPI(title="内网文件下载服务器")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


def is_mobile_user_agent(request: Request) -> bool:
    ua = request.headers.get("user-agent", "").lower()
    return any(k in ua for k in ("mobile", "android", "iphone", "ipad"))


def safe_resolve(path: Path) -> Path:
    try:
        p = path.resolve()
    except Exception:
        raise HTTPException(status_code=400, detail="非法路径")
    if not str(p).startswith(str(DOWNLOAD_DIR)):
        raise HTTPException(status_code=403, detail="访问被拒绝")
    return p


def format_file_size(size_bytes: int) -> str:
    """格式化文件大小"""
    for unit in ["B", "KB", "MB", "GB"]:
        if size_bytes < 1024.0:
            return f"{size_bytes:.1f} {unit}"
        size_bytes /= 1024.0
    return f"{size_bytes:.1f} TB"


@app.get("/", response_class=HTMLResponse)
async def index(request: Request, path: str = ""):
    # 浏览 download 目录，支持通过 ?path=subdir 进入子目录
    target = DOWNLOAD_DIR / path
    target = safe_resolve(target)
    if not target.exists() or not target.is_dir():
        raise HTTPException(status_code=404, detail="目录不存在")

    entries = []
    for it in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        stat = it.stat()
        # build a safe URL path (encode each path component)
        pos = os.path.join(path, it.name) if path else it.name
        relpath = "/".join(urllib.parse.quote(p) for p in Path(pos).parts)
        entries.append(
            {
                "name": it.name,
                "is_dir": it.is_dir(),
                "size": stat.st_size if it.is_file() else None,
                "size_formatted": format_file_size(stat.st_size) if it.is_file() else None,
                "mtime": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                "mtime_ts": stat.st_mtime,
                "relpath": relpath,
            }
        )

    # breadcrumbs
    crumbs = []
    if path:
        parts = Path(path).parts
        cur = ""
        for p in parts:
            cur = os.path.join(cur, p) if cur else p
            crumbs.append({"name": p, "path": cur})

    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            # arrange entries: directories (sorted by name) first, then files sorted by mtime desc
            "entries": (sorted([e for e in entries if e['is_dir']], key=lambda x: x['name'].lower()) +
                        sorted([e for e in entries if not e['is_dir']], key=lambda x: x['mtime_ts'], reverse=True)),
            "path": path,
            "crumbs": crumbs,
            "is_mobile": is_mobile_user_agent(request),
        },
    )


@app.get("/download/{file_path:path}")
async def download(request: Request, file_path: str):
    target = DOWNLOAD_DIR / file_path
    target = safe_resolve(target)
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")

    filename = target.name
    quoted = urllib.parse.quote(filename)
    disposition = f"attachment; filename*=UTF-8''{quoted}"

    headers = {"Content-Disposition": disposition}

    return FileResponse(path=str(target), headers=headers, media_type="application/octet-stream")


@app.post("/upload")
async def upload_file(
    file: UploadFile = File(...),
    path: str = Form(default="")
):
    """上传文件到指定目录"""
    try:
        # 确定保存路径
        target_dir = DOWNLOAD_DIR / path
        target_dir = safe_resolve(target_dir)

        if not target_dir.exists():
            target_dir.mkdir(parents=True, exist_ok=True)

        # 保存文件
        file_path = target_dir / file.filename
        file_ext = Path(file.filename).suffix.lower()

        # 如果文件已存在，添加时间戳
        if file_path.exists():
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            name_without_ext = file_path.stem
            file_path = target_dir / f"{name_without_ext}_{timestamp}{file_ext}"

        # 分块写入文件（不再有文件大小上限校验）
        total_size = 0
        with open(file_path, "wb") as f:
            while chunk := await file.read(1024 * 1024):  # 1MB chunks
                total_size += len(chunk)
                f.write(chunk)

        return JSONResponse(
            content={
                "success": True,
                "message": f"文件上传成功: {file.filename}",
                "filename": file.filename,
                "size": format_file_size(total_size)
            }
        )

    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "message": f"上传失败: {str(e)}"
            }
        )


@app.delete("/delete/{file_path:path}")
async def delete_file(file_path: str):
    """删除文件"""
    try:
        target = DOWNLOAD_DIR / file_path
        target = safe_resolve(target)

        if not target.exists():
            raise HTTPException(status_code=404, detail="文件不存在")

        if target.is_file():
            target.unlink()
            return JSONResponse(
                content={
                    "success": True,
                    "message": f"文件已删除: {target.name}"
                }
            )
        else:
            raise HTTPException(status_code=400, detail="只能删除文件，不能删除目录")

    except HTTPException:
        raise
    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "message": f"删除失败: {str(e)}"
            }
        )
