import os
import json
from datetime import datetime
from flask import Flask, render_template, request, jsonify, send_from_directory
from werkzeug.utils import secure_filename
import base64

app = Flask(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
IMAGES_DIR = os.path.join(BASE_DIR, "images")
ARCHIVE_DIR = os.path.join(IMAGES_DIR, "archive")
PLAYLIST_FILE = os.path.join(BASE_DIR, "playlist.json")
ALLOWED_EXTENSIONS = {"jpg", "jpeg", "png", "bmp", "webp"}

os.makedirs(IMAGES_DIR, exist_ok=True)
os.makedirs(ARCHIVE_DIR, exist_ok=True)

def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS

def load_playlist():
    if not os.path.exists(PLAYLIST_FILE):
        return []
    try:
        with open(PLAYLIST_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []

def save_playlist(data):
    with open(PLAYLIST_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)

def sync_playlist_with_folder():
    """Ensure newly dumped files in images/ show up in playlist.json.

    The images/archive/ subfolder is ignored so archived files never
    re-enter the playlist on their own.
    """
    current = load_playlist()
    existing_filenames = {item["filename"] for item in current}

    # Disk check (top-level files only; skip the archive/ subfolder)
    disk_files = [
        f for f in os.listdir(IMAGES_DIR)
        if f != "archive"
        and os.path.isfile(os.path.join(IMAGES_DIR, f)) and allowed_file(f)
    ]

    # Keep items still on disk
    updated = [item for item in current if item["filename"] in disk_files]
    
    # Append untracked files
    for df in sorted(disk_files):
        if df not in existing_filenames:
            updated.append({
                "filename": df,
                "start_date": None,
                "end_date": None
            })
            
    save_playlist(updated)
    return updated

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/images/<path:filename>")
def serve_image(filename):
    return send_from_directory(IMAGES_DIR, filename)

@app.route("/api/playlist", methods=["GET"])
def get_playlist():
    return jsonify(sync_playlist_with_folder())

@app.route("/api/playlist", methods=["POST"])
def update_playlist():
    data = request.json
    if not isinstance(data, list):
        return jsonify({"error": "Invalid format"}), 400
    save_playlist(data)
    return jsonify({"status": "success"})

@app.route("/api/upload", methods=["POST"])
def upload_file():
    if "file" not in request.files:
        return jsonify({"error": "No file uploaded"}), 400
    file = request.files["file"]
    if file.filename == "" or not allowed_file(file.filename):
        return jsonify({"error": "Invalid file format"}), 400
    
    filename = secure_filename(file.filename)
    dest = os.path.join(IMAGES_DIR, filename)
    file.save(dest)
    
    playlist = load_playlist()
    playlist.append({"filename": filename, "start_date": None, "end_date": None})
    save_playlist(playlist)
    
    return jsonify({"status": "success", "filename": filename})

@app.route("/api/save-canvas", methods=["POST"])
def save_canvas():
    data = request.json
    image_data = data.get("image")
    if not image_data or not image_data.startswith("data:image/png;base64,"):
        return jsonify({"error": "Invalid image payload"}), 400

    base64_str = image_data.split(",")[1]
    raw_bytes = base64.b64decode(base64_str)
    
    filename = f"text_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
    filepath = os.path.join(IMAGES_DIR, filename)
    
    with open(filepath, "wb") as f:
        f.write(raw_bytes)
        
    start_date = data.get("start_date") or None
    end_date = data.get("end_date") or None

    playlist = load_playlist()
    playlist.append({
        "filename": filename,
        "start_date": start_date,
        "end_date": end_date
    })
    save_playlist(playlist)

    return jsonify({"status": "success", "filename": filename})

@app.route("/api/delete", methods=["POST"])
def delete_file():
    filename = request.json.get("filename")
    if not filename:
        return jsonify({"error": "No filename provided"}), 400

    filepath = os.path.join(IMAGES_DIR, filename)
    if os.path.exists(filepath):
        os.remove(filepath)

    playlist = [item for item in load_playlist() if item["filename"] != filename]
    save_playlist(playlist)

    return jsonify({"status": "success"})

@app.route("/api/archive", methods=["POST"])
def archive_file():
    """Move image into images/archive/ (reversible) and drop from playlist."""
    filename = (request.json or {}).get("filename")
    if not filename:
        return jsonify({"error": "No filename provided"}), 400

    # Guard against path traversal: only a bare filename is allowed.
    if "/" in filename or "\\" in filename or ".." in filename:
        return jsonify({"error": "Invalid filename"}), 400
    safe = secure_filename(filename)
    if not safe or not allowed_file(safe):
        return jsonify({"error": "Invalid filename"}), 400

    src = os.path.join(IMAGES_DIR, filename)
    if not os.path.isfile(src):
        # Already gone from disk: just ensure it is out of the playlist.
        playlist = [item for item in load_playlist() if item["filename"] != filename]
        save_playlist(playlist)
        return jsonify({"status": "success", "note": "file not on disk; removed from playlist"})

    dest = os.path.join(ARCHIVE_DIR, filename)
    # Avoid clobbering an older archived copy: timestamp the name instead.
    if os.path.exists(dest):
        stem, ext = os.path.splitext(filename)
        dest = os.path.join(ARCHIVE_DIR, f"{stem}_{datetime.now().strftime('%Y%m%d_%H%M%S')}{ext}")
    os.rename(src, dest)

    playlist = [item for item in load_playlist() if item["filename"] != filename]
    save_playlist(playlist)

    return jsonify({"status": "success", "archived_as": os.path.basename(dest)})

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)