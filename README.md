# Productivity Tube
Turns long YouTube videos into ~30 minute lessons and tracks your progress. Runs locally.

## Run locally

You need Python 3.10 or newer, an internet connection, and an OpenRouter API key. Run these commands from the project folder (the one containing `app.py`).

### Windows PowerShell

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
if (!(Test-Path .env)) { Copy-Item .env.example .env }
notepad .env
```

In `.env`, replace the `OPENROUTER_API_KEY` placeholder with your own key, save the file, then start the app:

```powershell
python -m uvicorn app:app --reload
```

### macOS or Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
[ -f .env ] || cp .env.example .env
nano .env
```

Replace the `OPENROUTER_API_KEY` placeholder with your own key, save, then run:

```bash
python -m uvicorn app:app --reload
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). Leave the terminal running while you use the app; press `Ctrl+C` there to stop it.

## First use

1. Choose **Create account** and make a username and password. This app does not use email sign-in.
2. Create a playlist, open it, then paste a link to one YouTube video and choose **Add video**. A YouTube playlist-only URL is not accepted.
3. Wait for the background course build to finish. The video needs captions; videos under 40 minutes stay as one lesson.
4. Open a lesson to watch. Progress saves as you watch, and reopening the lesson resumes near the last saved position.
5. Use **Back to playlists** to switch playlists. From there you can rename or delete a playlist; on its lesson list you can edit a video's YouTube link.

If a build reports that the API key is missing, check `.env` and restart the server. If it cannot get captions, try a public video with captions enabled. The app needs internet access for YouTube thumbnails, captions and playback, plus OpenRouter for lesson generation.

## Local data and publishing

The app creates `data.db` in the working directory on first run; set `DB_PATH` to choose another location. It stores account names, password hashes, playlists, and progress. Your OpenRouter key belongs in `.env`, not in source files. Both `.env` and database files are ignored by Git; do not publish them. The app is designed for local use and should not be exposed as-is to the public internet.

## Notes
- Videos need captions. Videos under 40 minutes stay as one lesson.
- The library shows playlists in a thumbnail grid. A playlist uses its first video's YouTube thumbnail; select a playlist to browse its videos and lessons.
- Playlist names can be edited, video links can be replaced per lesson, and playlists can be deleted without removing videos used elsewhere. Use “back to playlists” to switch to another playlist.
- Adding a video starts a background build, so the page stays responsive while captions and lessons are prepared.
- Lesson position and watched time are saved as you watch; reopening a lesson resumes near its last saved position. A lesson is marked done after 90% of its duration is watched.
- Never commit `.env` or `data.db` (both are in `.gitignore`).
