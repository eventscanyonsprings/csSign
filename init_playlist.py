import os
import json

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
IMAGES_DIR = os.path.join(BASE_DIR, "images")
PLAYLIST_FILE = os.path.join(BASE_DIR, "playlist.json")

# Standard image extensions (matching signage.py)
PHOTO_EXTS = (".jpg", ".jpeg", ".png", ".bmp", ".webp")

def generate_playlist():
    if not os.path.exists(IMAGES_DIR):
        print(f"Error: Directory '{IMAGES_DIR}' does not exist.")
        return

    # Find all supported image files in images/
    files = sorted([
        f for f in os.listdir(IMAGES_DIR)
        if os.path.isfile(os.path.join(IMAGES_DIR, f)) and f.lower().endswith(PHOTO_EXTS)
    ])

    # Map files to default playlist schema
    playlist = [
        {
            "filename": filename,
            "start_date": None,
            "end_date": None
        }
        for filename in files
    ]

    # Write out to playlist.json
    with open(PLAYLIST_FILE, "w", encoding="utf-8") as f:
        json.dump(playlist, f, indent=2)

    print(f"Successfully generated '{PLAYLIST_FILE}' with {len(playlist)} image(s):")
    for item in playlist:
        print(f" - {item['filename']}")

if __name__ == "__main__":
    generate_playlist()