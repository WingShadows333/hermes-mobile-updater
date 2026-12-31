# hermes-mobile-updater

Install and update the official Hermes Mobile Android app (`ai.nousresearch.hermes.mobile`)
without Google Play.

The official app is distributed only through Google Play — no APK on the vendor site, no
F-Droid listing, no GitHub release. On a de-Googled phone (no Google Play Services in the
profile that runs the app) the app itself works fine: it is a client that talks to your own
Hermes gateway over HTTPS/WebSocket, and its welcome and Connect screens render without Play
Services. What is missing there is a way to install it and to keep it updated.

This script does that with the bytes Google serves:

- resolves the current version from Google Play through the anonymous Aurora-style token
  dispenser that [`goopdl`](https://github.com/Villoh/goopdl) talks to — no Google account;
- downloads the split APK set (base + ABI + locale + density);
- verifies every file against the Play integrity manifest (unpadded base64url SHA-256 and
  size) before anything is installed;
- installs with `adb install-multiple -r -g` and confirms the installed `versionCode`.

**Scanning this repo is not a trust claim.** Check the script — it is ~200 lines — or skip it
and use `--pull` to get the verified files and install them yourself.

## What this does *not* fix

- **Push notifications.** The official app receives push through Firebase Cloud Messaging
  only (`HermesMobileMessagingService` is a `FirebaseMessagingService`;
  `com.google.android.c2dm.permission.RECEIVE` is declared; no UnifiedPush or Web Push
  library is present). With no Google Play Services in that Android user profile, nothing
  is delivered. A UnifiedPush-capable client (e.g. `Hy4ri/hermes-mobile`, Ares, Conduit) is
  the de-Googled path today. Upstream request: `NousResearch/hermes-agent#173591`.
- **Play licensing (pairip).** The APK embeds Google's `com.pairip.licensecheck` and the
  `com.android.vending.CHECK_LICENSE` permission, and what it does depends on the user
  profile. Observed with 1.0.0 (versionCode 65), Pixel 9 Pro, Android 17 (API 37):
  - Play Services and Play Store **not installed in the user that runs the app** → the app
    launches, connects to a self-hosted gateway and stays up past 30 s; no dialog; `logcat`
    shows `PairipHooks: replaced pairip Application class with its parent`. Installed from
    `adb` (no Play signing context) — the licence check does not block here.
  - Play Services **installed but disabled** → reported to fail about 6 s after launch with
    "Something went wrong — Check that Google Play is enabled" (upstream issue
    `NousResearch/hermes-agent#178728`).
  If you see that dialog, the working configuration is a user profile with no Play Services
  at all (the app itself needs none), or use a UnifiedPush client instead. Play Billing
  (in-app purchases) will not work either way.

## Requirements

- Python 3.9+
- `goopdl` (`pip install goopdl`) — or pass `--goopdl /path/to/goopdl`
- `adb` (Android platform-tools) — device mode only

## Usage

Pull the current release and verify it (no phone needed):

```bash
python3 hermes-mobile-updater.py --pull ./apk
# -> ./apk/ai.nousresearch.hermes.mobile-65/*.apk + manifest.json
adb install-multiple -r -g ./apk/ai.nousresearch.hermes.mobile-65/*.apk
```

Keep a connected phone up to date (idempotent; exits 0 and prints nothing new when current):

```bash
python3 hermes-mobile-updater.py --serial 192.168.1.50:39000
```

Run it from cron/systemd-timer for unattended updates; it prints one line only when it
installs something or fails, so it is safe to route the output to a notification channel.

`--dry-run` reports what Play serves versus what is installed.

## Updating the script's target

The app is published under one application id. If Nous ever ships a beta channel under a
different id, pass `--package`.

## Licence

MIT — see `LICENSE`.
