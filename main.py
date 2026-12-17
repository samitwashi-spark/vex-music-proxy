import re
import subprocess
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
import yt_dlp

app = FastAPI(title="VEX Music Proxy")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET"],
    allow_headers=["*"],
)

VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


@app.get("/")
def health():
    return {"status": "ok", "service": "vex-music-proxy"}


@app.get("/search")
def search(
    q: str = Query(..., min_length=1, max_length=100),
    limit: int = Query(8, ge=1, le=15),
):
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": True,
        "skip_download": True,
    }
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(f"ytsearch{limit}:{q}", download=False)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Search failed: {e}")

    items = []
    for entry in (info or {}).get("entries") or []:
        vid = entry.get("id")
        if not vid or not VIDEO_ID_RE.match(vid):
            continue
        items.append({
            "id": vid,
            "title": (entry.get("title") or "Untitled")[:60],
            "artist": (entry.get("uploader") or entry.get("channel") or "YouTube")[:36],
            "duration": int(entry.get("duration") or 0),
        })
    return {"results": items}


@app.get("/stream/{video_id}")
def stream(video_id: str):
    if not VIDEO_ID_RE.match(video_id):
        raise HTTPException(status_code=400, detail="Invalid video ID")

    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "format": "bestaudio/best",
        "noplaylist": True,
    }
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(
                f"https://www.youtube.com/watch?v={video_id}",
                download=False,
            )
        audio_url = info.get("url")
        if not audio_url:
            raise RuntimeError("No audio URL returned")
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Resolve failed: {e}")

    ffmpeg_cmd = [
        "ffmpeg",
        "-loglevel", "error",
        "-reconnect", "1",
        "-reconnect_streamed", "1",
        "-reconnect_delay_max", "5",
        "-i", audio_url,
        "-vn",
        "-acodec", "libmp3lame",
        "-b:a", "96k",
        "-ar", "44100",
        "-ac", "1",
        "-f", "mp3",
        "pipe:1",
    ]

    proc = subprocess.Popen(
        ffmpeg_cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        bufsize=65536,
    )

    def generate():
        try:
            while True:
                chunk = proc.stdout.read(16384)
                if not chunk:
                    break
                yield chunk
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()

    return StreamingResponse(
        generate(),
        media_type="audio/mpeg",
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
      )
