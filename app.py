import hashlib, hmac, json, math, os, re, secrets, sqlite3, time
from pathlib import Path
import httpx
from concurrent.futures import ThreadPoolExecutor
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request, Response, Depends, BackgroundTasks
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from youtube_transcript_api import YouTubeTranscriptApi

load_dotenv()
DB = os.getenv("DB_PATH", "data.db")
MODEL = os.getenv("OPENROUTER_MODEL", "openrouter/free")
app = FastAPI()
STATIC_DIR = Path(__file__).resolve().parent / "static"
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

def db():
    c = sqlite3.connect(DB, timeout=30)
    c.row_factory = sqlite3.Row
    return c

def query(sql, args=()):
    c = db()
    try:
        with c:
            cur = c.execute(sql, args)
            rows = cur.fetchall()
        return rows if cur.description else cur.lastrowid
    finally:
        c.close()

for stmt in """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT UNIQUE, salt BLOB, hash BLOB);
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, user_id INT);
CREATE TABLE IF NOT EXISTS videos(id TEXT PRIMARY KEY, title TEXT, parts TEXT);
CREATE TABLE IF NOT EXISTS playlists(id INTEGER PRIMARY KEY, user_id INT, name TEXT);
CREATE TABLE IF NOT EXISTS courses(playlist_id INT, video_id TEXT, UNIQUE(playlist_id, video_id));
CREATE TABLE IF NOT EXISTS progress(user_id INT, video_id TEXT, part INT, position REAL,
  watched REAL, updated REAL, PRIMARY KEY(user_id, video_id, part));
CREATE TABLE IF NOT EXISTS course_jobs(id TEXT PRIMARY KEY, user_id INT, playlist_id INT,
  video_id TEXT, status TEXT, error TEXT, updated REAL);
""".split(";"):
    if stmt.strip():
        query(stmt)
query("""UPDATE course_jobs SET status='failed',
  error='The server restarted before this course finished building.'
  WHERE status IN ('queued', 'running')""")

# ---------- login ----------
class Login(BaseModel):
    name: str
    password: str

def hashed(pw, salt):
    return hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1)

def user(request: Request):
    r = query("SELECT user_id FROM sessions WHERE token=?", (request.cookies.get("session", ""),))
    if not r:
        raise HTTPException(401, "Please log in")
    return r[0]["user_id"]

def start_session(response, uid):
    token = secrets.token_urlsafe(32)
    query("INSERT INTO sessions VALUES(?,?)", (token, uid))
    response.set_cookie("session", token, httponly=True, samesite="strict", max_age=30 * 86400)

@app.post("/api/register")
def register(b: Login, response: Response):
    if len(b.name.strip()) < 3 or len(b.password) < 6:
        raise HTTPException(400, "Use at least 3 characters for the name and 6 for the password")
    salt = secrets.token_bytes(16)
    try:
        uid = query("INSERT INTO users(name,salt,hash) VALUES(?,?,?)",
                    (b.name.strip(), salt, hashed(b.password, salt)))
    except sqlite3.IntegrityError:
        raise HTTPException(400, "That name is taken")
    start_session(response, uid)

@app.post("/api/login")
def login(b: Login, response: Response):
    r = query("SELECT * FROM users WHERE name=?", (b.name.strip(),))
    if not r or not hmac.compare_digest(r[0]["hash"], hashed(b.password, r[0]["salt"])):
        raise HTTPException(401, "Wrong name or password")
    start_session(response, r[0]["id"])

@app.post("/api/logout")
def logout(request: Request, response: Response):
    query("DELETE FROM sessions WHERE token=?", (request.cookies.get("session", ""),))
    response.delete_cookie("session")

# ---------- video to course ----------
def video_id(url):
    m = re.search(r"(?:youtu\.be/|[?&]v=|/(?:shorts|embed|live)/)([\w-]{11})(?![\w-])", url)
    if not m:
        raise HTTPException(400, "Paste a YouTube video link (playlist-only links are not supported)")
    return m.group(1)

def get_captions(vid):
    api = YouTubeTranscriptApi()
    try:
        found = list(api.list(vid))
        # prefer English, otherwise whatever the video has
        best = next((t for t in found if t.language_code.startswith("en")), found[0])
        return [(s.start, s.duration, s.text) for s in best.fetch()]
    except Exception as e:
        raise HTTPException(400, f"Could not get captions ({type(e).__name__}). The video may have none, or YouTube blocked the request.")

def get_title(vid):
    try:
        return httpx.get("https://www.youtube.com/oembed", params={
            "url": f"https://youtu.be/{vid}", "format": "json"}, timeout=15).json()["title"]
    except Exception:
        return f"Video {vid}"

def call_ai(key, prompt):
    r = httpx.post("https://openrouter.ai/api/v1/chat/completions",
        headers={"Authorization": f"Bearer {key}"}, timeout=60,
        json={"model": MODEL, "messages": [{"role": "user", "content": prompt}]})
    r.raise_for_status()
    out = r.json()["choices"][0]["message"]["content"]
    parts = json.loads(out[out.index("{"):out.rindex("}") + 1])["parts"]
    return [{"start": float(p["start"]), "title": str(p["title"]),
             "summary": str(p.get("summary", ""))} for p in parts]

def ask_ai(text):
    """One AI request, never waiting more than 60 seconds. Returns [] if it fails."""
    key = os.getenv("OPENROUTER_API_KEY")
    if not key:
        raise HTTPException(500, "Add OPENROUTER_API_KEY to your .env file and restart")
    prompt = ("Below are short samples from a video transcript, one per minute, each starting with its time in seconds. "
              "Split the video into lessons of about 30 minutes (20 to 40), cutting where the topic changes. "
              'Reply with JSON only: {"parts":[{"start":0,"title":"...","summary":"one sentence"}]}\n\n' + text)
    print(f"Asking AI ({len(prompt)} characters)...", flush=True)
    began = time.time()
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        found = pool.submit(call_ai, key, prompt).result(timeout=60)
        print(f"AI answered in {time.time() - began:.0f}s", flush=True)
        return found
    except Exception as e:
        print("AI failed, using equal parts:", type(e).__name__, e, flush=True)
        return []
    finally:
        pool.shutdown(wait=False)

def tidy(found, end):
    """Force the AI's cut points into sensible lengths (15 to 40 minutes)."""
    kept = [{"start": 0.0, "title": "Introduction", "summary": ""}]
    for p in sorted(found, key=lambda p: p["start"]):
        if p["start"] < 60:
            kept[0] = {**p, "start": 0.0}
        elif p["start"] - kept[-1]["start"] >= 900 and end - p["start"] >= 600:
            kept.append(p)
    parts = []
    for i, p in enumerate(kept):
        stop = kept[i + 1]["start"] if i + 1 < len(kept) else end
        n = max(1, math.ceil((stop - p["start"]) / 2400))
        size = (stop - p["start"]) / n
        for k in range(n):
            parts.append({"start": int(p["start"] + k * size), "end": int(p["start"] + (k + 1) * size),
                          "title": p["title"] + (f" ({k + 1})" if n > 1 else ""), "summary": p["summary"]})
    return parts

def build_parts(captions, title):
    end = captions[-1][0] + captions[-1][1]
    if end <= 2400:
        return [{"start": 0, "end": math.ceil(end), "title": title, "summary": ""}]
    lines, buf, start = [], "", captions[0][0]
    for s, _, text in captions:  # keep only the first 200 characters of each minute
        if s - start >= 60:
            lines.append(f"{int(start)} {buf[:200]}")
            buf, start = "", s
        buf += " " + text.replace("\n", " ")
    lines.append(f"{int(start)} {buf[:200]}")
    found = ask_ai("\n".join(lines))
    if found:
        return tidy(found, end)
    n = math.ceil(end / 1800)
    return [{"start": int(i * end / n), "end": int((i + 1) * end / n),
             "title": f"Part {i + 1}", "summary": ""} for i in range(n)]

# ---------- playlists, courses, progress ----------
class Name(BaseModel):
    name: str

class Link(BaseModel):
    url: str

class Progress(BaseModel):
    video_id: str
    part: int
    position: float
    played: float

def own(pid, uid):
    if not query("SELECT 1 FROM playlists WHERE id=? AND user_id=?", (pid, uid)):
        raise HTTPException(404, "Playlist not found")

@app.get("/api/library")
def library(uid=Depends(user)):
    rows = query("""SELECT p.id,p.name,COUNT(c.video_id) AS video_count,
      (SELECT c2.video_id FROM courses c2 JOIN videos v2 ON v2.id=c2.video_id
       WHERE c2.playlist_id=p.id ORDER BY c2.rowid LIMIT 1) AS cover_video_id
      FROM playlists p LEFT JOIN courses c ON c.playlist_id=p.id
      WHERE p.user_id=? GROUP BY p.id,p.name ORDER BY p.id""", (uid,))
    return [dict(row) for row in rows]

@app.get("/api/playlists/{pid}")
def get_playlist(pid: int, uid=Depends(user)):
    playlist = query("SELECT name FROM playlists WHERE id=? AND user_id=?", (pid, uid))
    if not playlist:
        raise HTTPException(404, "Playlist not found")
    prog = {(r["video_id"], r["part"]): r for r in query("SELECT * FROM progress WHERE user_id=?", (uid,))}
    courses = []
    for v in query("""SELECT v.* FROM videos v JOIN courses c ON c.video_id=v.id
      WHERE c.playlist_id=? ORDER BY c.rowid""", (pid,)):
        parts = json.loads(v["parts"])
        for i, part in enumerate(parts):
            r = prog.get((v["id"], i))
            part["position"] = r["position"] if r else part["start"]
            part["watched"] = r["watched"] if r else 0
            part["done"] = part["watched"] >= 0.9 * (part["end"] - part["start"])
        courses.append({"id": v["id"], "title": v["title"], "parts": parts})
    return {"id": pid, "name": playlist[0]["name"], "courses": courses}

@app.post("/api/playlists")
def add_playlist(b: Name, uid=Depends(user)):
    if not b.name.strip():
        raise HTTPException(400, "Give the playlist a name")
    return {"id": query("INSERT INTO playlists(user_id,name) VALUES(?,?)", (uid, b.name.strip()))}

@app.patch("/api/playlists/{pid}")
def rename_playlist(pid: int, b: Name, uid=Depends(user)):
    if not b.name.strip():
        raise HTTPException(400, "Give the playlist a name")
    own(pid, uid)
    query("UPDATE playlists SET name=? WHERE id=? AND user_id=?", (b.name.strip(), pid, uid))
    return {"id": pid, "name": b.name.strip()}

@app.delete("/api/playlists/{pid}")
def delete_playlist(pid: int, uid=Depends(user)):
    c = db()
    try:
        with c:
            if not c.execute("SELECT 1 FROM playlists WHERE id=? AND user_id=?", (pid, uid)).fetchone():
                raise HTTPException(404, "Playlist not found")
            c.execute("""UPDATE course_jobs SET status='cancelled',error='The playlist was deleted.',updated=?
              WHERE playlist_id=? AND status IN ('queued','running')""", (time.time(), pid))
            c.execute("DELETE FROM courses WHERE playlist_id=?", (pid,))
            c.execute("DELETE FROM playlists WHERE id=? AND user_id=?", (pid, uid))
    finally:
        c.close()
    return {"ok": True}

def start_course_job(job_id, pid):
    c = db()
    try:
        with c:
            job = c.execute("SELECT status FROM course_jobs WHERE id=? AND playlist_id=?", (job_id, pid)).fetchone()
            playlist = c.execute("SELECT 1 FROM playlists WHERE id=?", (pid,)).fetchone()
            if not job or job["status"] != "queued" or not playlist:
                return False
            c.execute("UPDATE course_jobs SET status='running',updated=? WHERE id=?", (time.time(), job_id))
            return True
    finally:
        c.close()

def finish_course_job(job_id, pid, vid):
    c = db()
    try:
        with c:
            job = c.execute("SELECT status FROM course_jobs WHERE id=? AND playlist_id=?", (job_id, pid)).fetchone()
            if not job or job["status"] != "running":
                return
            if not c.execute("SELECT 1 FROM playlists WHERE id=?", (pid,)).fetchone():
                c.execute("""UPDATE course_jobs SET status='failed',error='Playlist not found.',updated=?
                  WHERE id=? AND status='running'""", (time.time(), job_id))
                return
            c.execute("INSERT OR IGNORE INTO courses VALUES(?,?)", (pid, vid))
            c.execute("UPDATE course_jobs SET status='ready',error=NULL,updated=? WHERE id=?", (time.time(), job_id))
    finally:
        c.close()

def build_course(job_id, pid, vid):
    if not start_course_job(job_id, pid):
        return
    try:
        if not query("SELECT 1 FROM videos WHERE id=?", (vid,)):
            title = get_title(vid)
            print("Fetching captions...", flush=True)
            captions = get_captions(vid)
            print(f"Got {len(captions)} caption lines", flush=True)
            parts = build_parts(captions, title)
            query("INSERT OR IGNORE INTO videos VALUES(?,?,?)", (vid, title, json.dumps(parts)))
        finish_course_job(job_id, pid, vid)
    except HTTPException as e:
        query("UPDATE course_jobs SET status='failed',error=?,updated=? WHERE id=? AND status='running'",
              (str(e.detail), time.time(), job_id))
    except Exception as e:
        query("UPDATE course_jobs SET status='failed',error=?,updated=? WHERE id=? AND status='running'",
              ("Course building failed unexpectedly. Please try again.", time.time(), job_id))
        print(f"Course job {job_id} failed: {type(e).__name__}: {e}", flush=True)

@app.post("/api/playlists/{pid}/courses")
def add_course(pid: int, b: Link, background_tasks: BackgroundTasks, uid=Depends(user)):
    own(pid, uid)
    vid = video_id(b.url)
    if query("SELECT 1 FROM videos WHERE id=?", (vid,)):
        query("INSERT OR IGNORE INTO courses VALUES(?,?)", (pid, vid))
        return {"status": "ready", "video_id": vid}
    active = query("""SELECT id FROM course_jobs WHERE user_id=? AND playlist_id=?
      AND video_id=? AND status IN ('queued','running')""", (uid, pid, vid))
    if active:
        return {"job_id": active[0]["id"], "status": active[0]["status"], "video_id": vid}
    job_id = secrets.token_urlsafe(16)
    query("INSERT INTO course_jobs VALUES(?,?,?,?,?,?,?)",
          (job_id, uid, pid, vid, "queued", None, time.time()))
    background_tasks.add_task(build_course, job_id, pid, vid)
    return {"job_id": job_id, "status": "queued", "video_id": vid}

@app.delete("/api/playlists/{pid}/courses/{vid}")
def remove_course(pid: int, vid: str, uid=Depends(user)):
    own(pid, uid)
    if not query("SELECT 1 FROM courses WHERE playlist_id=? AND video_id=?", (pid, vid)):
        raise HTTPException(404, "Video not found in this playlist")
    query("DELETE FROM courses WHERE playlist_id=? AND video_id=?", (pid, vid))
    return {"ok": True}

@app.get("/api/course-jobs/{job_id}")
def course_job(job_id: str, uid=Depends(user)):
    rows = query("SELECT user_id,status,error FROM course_jobs WHERE id=?", (job_id,))
    if not rows or rows[0]["user_id"] != uid:
        raise HTTPException(404, "Course build not found")
    return {"status": rows[0]["status"], "error": rows[0]["error"]}

@app.post("/api/progress")
def save_progress(b: Progress, uid=Depends(user)):
    query("""INSERT INTO progress VALUES(?,?,?,?,?,?)
      ON CONFLICT(user_id,video_id,part) DO UPDATE SET position=excluded.position,
      watched=watched+excluded.watched, updated=excluded.updated""",
      (uid, b.video_id, b.part, b.position, min(max(b.played, 0), 30), time.time()))

@app.get("/")
def home():
    return FileResponse(STATIC_DIR / "index.html")
