# drop-content

The shoots the Shootsie app downloads. About five are live at a time; new ones arrive and old ones leave. Public on purpose: everything here is already visible to the app.

Served by GitHub Pages at `https://sadogecrypto.github.io/drop-content/`. **Whatever is on `main` is live.**

| Path | What it is |
| --- | --- |
| `shoots.json` | The live list: which shoot runs when. Until it exists, the app offers the shoot that comes with it. |
| `shoots/<id>/` | One whole package per shoot: `package.json` with its pictures and voices. |
| `samples/<id>/` | What plays on the shoot's card: `main.mp4`, cut to its song, and `backup.mp4`, cut to its backup song. **No sound:** this repo is public, so songs can't be in it. |
| `staging/` | Test lists. They are online, but only a test build pointed at one reads it. |
| `schema/` | The rules, the checker and the rollback command. |
| `weekly-drop-feed.json` | The old format, for test builds up to build 3. Nothing checks it any more. Leave it alone. |

## Rules

- Run `python schema/validate.py` before you merge anything. It also runs on every pull request. Do not merge a failing one.
- **A published package or sample never changes.** Phones already have it. Give a fixed version a new id. The one exception is new pictures and clips of the model, and samples remade from them: `schema/refreshed.json` names the exact new package or videos, and phones download them again.
- List the next two shoots before they start, so phones can download them and switch on time by themselves.
- Keep at least one finished shoot in `spares`. The rollback uses it, and it fills in when a new shoot is late.
- Keep secrets, pipeline code and drafts out of this repo. It is public. So is a package that no list mentions yet.

You need Python 3 and `pip install jsonschema`.

## Add a shoot

1. Put the package in `shoots/<id>/` and its videos in `samples/<id>/`. The folder name is the package's `id`.
2. Add it to `shoots.json`:

```json
{
  "format": 2,
  "updatedAt": "2027-01-07T12:00:00Z",
  "blocked": [],
  "spares": ["simmer-down"],
  "schedule": { "timeZone": "America/New_York", "time": "19:00", "days": ["mon", "thu"] },
  "shoots": [
    {
      "id": "sugar-rush",
      "name": "Sugar rush",
      "tagline": "Sweet for one second. Then bring the trouble.",
      "startsAt": "2027-01-08T00:00:00Z",
      "endsAt": "2027-01-26T00:00:00Z",
      "package": "https://sadogecrypto.github.io/drop-content/shoots/sugar-rush/package.json",
      "sha256": "the fingerprint of package.json",
      "samples": {
        "main": { "url": "https://sadogecrypto.github.io/drop-content/samples/sugar-rush/main.mp4", "sha256": "...", "bytes": 1280772 }
      },
      "needsApp": "1.0"
    }
  ]
}
```

3. Run the checker. If something doesn't match the files, it prints what it must be.

- Dates must end in `Z` (UTC). 7 pm in New York is midnight UTC in winter and 11 pm UTC in summer.
- `name` and `tagline` repeat what the package says, so a card can show before the package has downloaded.
- `schedule` is when new shoots arrive. The app counts down to it when nothing newer is listed.
- Phones with an older app show only the shoot that started last.

## What is checked

- **Package:** the recipe turns into an exact video with nothing to guess, every file is there with the right size and fingerprint, nothing extra is in the folder, no picture carries hidden details such as a name or place, and it is under 80 MB.
- **Samples:** a real mp4 under 5 MB, with no sound and no hidden details.
- **List:** dates, names, addresses and fingerprints. It warns about fewer than five shoots at once, fewer than two listed ahead, a start that is off the schedule, a spare holding a place, and no spare left.
- **Changes:** a package or sample that is already on `main` has not been edited.

## Pull a shoot, or require an update

Both go in `shoots.json`. The app picks them up the next time it loads the list, and keeps them for offline use.

- `"blocked": ["sugar-rush"]` stops the app offering a shoot, including its saved copy. The others stay.
- `"minAppVersion": "1.1"` locks older versions behind an update screen. Only set it once that version is live in the App Store, or people have nothing to update to.
- `needsApp` on one shoot is gentler: older versions skip that shoot.

## Pull a bad shoot

One command takes a shoot out and puts a spare in its place, on the same dates:

```
python schema/rollback.py sugar-rush --pr
```

It opens a pull request. **Merging it publishes the change.** Run it from an up-to-date `main`; it needs the `gh` command line tool.

- Leave out the name to pull the newest live shoot. A shoot that hasn't started yet can be pulled too.
- The bad shoot is added to `blocked`, so phones stop offering their saved copy. A fixed version needs a new id.
- With no spare left, the place stays empty and people still have the other shoots. Add `--with ID` to choose any other shoot in this repo.
- Leave out `--pr` to try it on your copy only.
- Nothing changes if the replacement doesn't pass the checks.
