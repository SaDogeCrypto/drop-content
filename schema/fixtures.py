"""Builds small, valid packages and lists for the tests."""
import copy, hashlib, json, os

import validate as v

JPG, MP3, MP4 = b"\xff\xd8\xff" + b"picture", b"ID3" + b"voice", b"\0\0\0\x18ftypmp42video"
SCHEDULE = {"timeZone": "America/New_York", "time": "19:00", "days": ["mon", "thu"]}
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
    write(os.path.join(root, "samples", shoot_id, "main.mp4"), MP4 + shoot_id.encode())
    return folder


def entry(root, shoot_id, start, end, **extra):
    """A list entry. Without a package in `root` it is only good for tests that never read one."""
    starts, ends = start + "T00:00:00Z", end + "T00:00:00Z"
    if os.path.isfile(os.path.join(root, "shoots", shoot_id, "package.json")):
        return dict(v.entry_for(root, shoot_id, starts, ends), **extra)
    sample = {"url": v.sample_address(shoot_id, "main"), "sha256": "0" * 64, "bytes": 1}
    return dict({"id": shoot_id, "name": shoot_id.title(), "startsAt": starts, "endsAt": ends, "package": v.address(shoot_id),
                 "sha256": "0" * 64, "samples": {"main": sample}, "needsApp": "1.0"}, **extra)


def listing(*shoots, **extra):
    return copy.deepcopy(dict({"format": 2, "updatedAt": "2027-01-01T00:00:00Z", "blocked": [], "schedule": SCHEDULE,
                               "shoots": list(shoots)}, **extra))
