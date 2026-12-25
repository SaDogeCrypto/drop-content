"""Builds small, valid packages and lists for the tests."""
import copy, hashlib, json, os

import validate as v

JPG, MP3 = b"\xff\xd8\xff" + b"picture", b"ID3" + b"voice"
POSES = ["a", "b", "c", "d"]


def package(shoot_id):
    section = {"from": 0, "to": 5, "opens": "clear", "background": {"type": "color", "color": "#000000"},
               "layout": {"type": "full"}, "in": {"move": "cut"}, "during": {"move": "still"}, "out": {"move": "cut"},
               "look": {"color": "color", "whenFrozen": "same", "border": "none", "shadow": False},
               "cues": [{"at": i, "pose": p, "show": "photo", "crop": "wide"} for i, p in enumerate(POSES)],
               "changes": [], "accents": []}
    files = {"poses/%s.%s" % (p, k): d for p in POSES for k, d in (("jpg", JPG + p.encode()), ("mp3", MP3 + p.encode()))}
    return {"format": 2, "id": shoot_id, "name": shoot_id.title(), "caption": "#shootsie",
            "sound": {"title": "T", "artist": "A", "url": "https://www.tiktok.com/music/x-1", "search": "T A",
                      "length": 10, "beats": [1, 2, 3, 4, 5]},
            "poses": [{"id": p, "line": "Hold it.", "text": "Hold", "image": "poses/%s.jpg" % p,
                       "voice": "poses/%s.mp3" % p, "framing": "close_up"} for p in POSES],
            "style": {"clicks": "none", "sections": [section], "overlays": []},
            "files": {k: {"bytes": len(d), "sha256": hashlib.sha256(d).hexdigest()} for k, d in files.items()}}, files


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def add_package(root, shoot_id, edit=None):
    p, files = package(shoot_id)
    if edit:
        edit(p)
    folder = os.path.join(root, "shoots", shoot_id)
    for name, data in files.items():
        write(os.path.join(folder, name), data)
    write(os.path.join(folder, "package.json"), json.dumps(p).encode())
    return folder


def entry(root, shoot_id, start, end, **extra):
    path = os.path.join(root, "shoots", shoot_id, "package.json")
    sha = hashlib.sha256(v.read(path)).hexdigest() if os.path.isfile(path) else "0" * 64
    return dict({"id": shoot_id, "startsAt": start + "T00:00:00Z", "endsAt": end + "T00:00:00Z",
                 "package": v.address(shoot_id), "sha256": sha, "needsApp": "1.0"}, **extra)


def listing(*shoots, **extra):
    return copy.deepcopy(dict({"format": 2, "updatedAt": "2027-01-01T00:00:00Z", "blocked": [], "shoots": list(shoots)}, **extra))
