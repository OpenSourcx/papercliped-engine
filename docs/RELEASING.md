# Releasing

How a release is cut and signed. Why it is signed, and what each installer checks, is in [SECURITY.md](SECURITY.md#release-signing).
In short: CI signs a small manifest (version, SHA-256, size, file name) with an Ed25519 key that only CI holds; every installer
and the root update helper verify it with the public key pinned in this repository. No signature, no install.

## One-time key setup (a maintainer, on their own machine)

Never in CI, and never in a shared terminal log.

```sh
git pull
node scripts/release-keygen.mjs --set-secret          # needs `gh auth login` with access to the repository
git add deploy/release-signing.pub
git commit -m "Pin the release signing public key"     # review it: it must be a PUBLIC KEY block
git push
```

`--set-secret` pipes the private key to `gh secret set RELEASE_SIGNING_KEY` and never shows it or writes it to disk. Without
`--set-secret` the script prints the private key once on stdout instead; paste it into Settings, Secrets and variables, Actions,
as `RELEASE_SIGNING_KEY`, then clear the terminal. Keep an offline backup (a password manager entry or a printed copy in a safe);
if the key is lost, see "Rotating the key" below for what that costs.

`deploy/release-signing.pub` is a PEM public key (`openssl pkeyutl` reads it directly). It is committed, shipped in every
release and inlined into the `get.sh` each release carries. It doesn't exist until you run the generator, and until then no
release can be built (CI stops on a tag) and no build of the code installs anything; the failure says
"run scripts/release-keygen.mjs".

Also worth doing once: restrict who can push `v*` tags (Settings, Rules), and attach the secret to a `release` environment with
required reviewers.

## What a release contains

| Artifact | Signed with | Published to |
| --- | --- | --- |
| `epaperclip.tar.gz`, `.sha256`, `epaperclip.manifest.json`, `epaperclip.manifest.sig`, `get.sh` | the release key (`scripts/sign-release.mjs`) | GitHub release |
| `epaperclip-worker-<worker version>.tar.gz`, `epaperclip-worker.manifest.json`, `epaperclip-worker.manifest.sig` | the same key, its own manifest (`scripts/sign-worker-release.mjs`) | GitHub release, and inside the npm package |
| the `.deb` | the APT repository's own key (`scripts/publish-apt.sh`) | the APT repository (stable releases only) |
| the npm package `epaperclip` | npm provenance (Trusted Publishing) | npm (`latest`, or `next` for a candidate) |

The worker tarball holds the program, `install.sh`, `VERSION` and what lets a host manage the worker: `install-manage.sh`, the root
helper `epw-admin`, `verify-release.sh` and `release-signing.pub`.

The worker release keeps its own version (`packages/worker-daemon/package.json`), not the tag's. Raise it when the worker changed:
the console's "Update worker" installs the worker from the host's tag and refuses one that isn't newer. A manifest names the file it
signs, so the host's and the worker's can't stand in for each other. `npm/epaperclip/scripts/prepack.mjs` refuses to pack
without both signed releases.

## Cutting a release candidate

```sh
git tag v1.0.0-rc1
git push origin v1.0.0-rc1
```

A tag with a hyphen builds, tests, signs and publishes a GitHub **pre-release**, publishes npm with `--tag next` (so `latest` is
untouched) and leaves the APT repository alone. "Latest" on GitHub, `get.sh` from `releases/latest` and the console's
update notice ignore it. Install it on a test host as described in [INSTALL.md](INSTALL.md#release-candidates).

## Cutting a stable release

```sh
git tag v1.0.0
git push origin v1.0.0
```

CI runs typecheck, test, build and the installer tests on simulated hosts, packages, signs, then publishes the GitHub release,
the APT repository and npm `latest`. The build fails, and nothing is published, if `RELEASE_SIGNING_KEY` or
`deploy/release-signing.pub` is missing, or if the key doesn't match the pinned public key (`scripts/sign-release.mjs` verifies
its own output before it writes it).

Before tagging: the version in the tag is what gets signed, so it must be the one you mean. Versions are `MAJOR.MINOR.PATCH`,
optionally `-rc1`, `-beta1`. After it is out, check one release by hand (see SECURITY.md) or run `get.sh` on a test host.

## When one platform fails after the release exists

The publish order is GitHub release, npm, the update feed, then APT. APT is a hard failure (a half-published repository is worse
than none) but runs last, so it can't stop the others. If a step fails after the GitHub release was created, a re-run of the
job can't repair it (it would create the release again). Use the repair job instead, from `main`:

```sh
gh workflow run release.yml --ref main -f republish_tag=v1.0.0
```

It re-runs only npm, the update feed and APT for that tag, from that release's own signed assets (`gh release download`), with
the same rules: `latest` or `next` by the tag, APT for stable tags only. npm Trusted Publishing is bound to `release.yml`, which
is why this lives in the same file. A new npm version appears in the registry about four to five minutes after npm reports it
published; check `npm view epaperclip dist-tags` before deciding it failed.

**The APT secrets.** `APT_SIGNING_KEY` must be the ASCII-armored *private* key whose public half is
`deploy/apt/epaperclip-archive-keyring.asc`, and `APT_SIGNING_PASSPHRASE` its passphrase if it has one. Set them from the machine
that holds the key, never by pasting them anywhere else:

```sh
gpg --armor --export-secret-keys <KEYID> | gh secret set APT_SIGNING_KEY
gh secret set APT_SIGNING_PASSPHRASE        # only if the key has a passphrase
```

`scripts/publish-apt.sh` imports the key with `gpg --batch --import` and stops with "APT_SIGNING_KEY isn't a key gpg can import"
if the secret holds anything else (a public key, a file name, a key with its line breaks turned into `\n`). v1.0.0 hit exactly
that: the other R2 and signing secrets were fine. The APT step also exits quietly, reporting success, when a secret is
*missing*, so after the first stable tag check the repository itself, not the green mark.

## What users get from a release

A release is not only the tag. After the GitHub release is published, CI:

1. publishes the signed APT repository (final releases only),
2. publishes the **signed update feed** (`https://updates.papercliped.co/feed.json` and its signature) with every release, its channel and notes. The step never fails a release; devices fall back to GitHub's release list,
3. publishes the npm package.

Installed devices read the feed on their channel, so the order that matters to users is: **tag a release candidate, let people on the candidate channel try it, then tag the final release** (same commit or later). A final tag (no hyphen) is what everyone on the default channel is offered. See [UPDATES.md](UPDATES.md).

### Pulling a bad release

Add its version and a reason to `deploy/withdrawn-releases.txt`, push, and tag the next release. The feed then marks the version withdrawn: devices never offer it and warn any that run it. The GitHub release itself can stay (a pulled release's files still verify); withdrawing is about what devices are told.

### Before the first final release

`1.0.0` is the first release that moves devices on the default channel. Until then devices on it see "No final release yet" and only people who opt in to release candidates are offered anything.

## Rotating the key

Installed hosts only trust the key they were installed with, so a new key must ride in a release the old key signed.

1. `node scripts/release-keygen.mjs --public-out new.pub` (no `--set-secret`). Keep the printed private key aside.
2. `cp new.pub deploy/release-signing.pub`, commit, and tag a release as usual. The secret still holds the old private key, so this
   bridge release is signed by the old key and carries the new public key. Hosts update to it.
3. Once hosts have moved, store the new private key as `RELEASE_SIGNING_KEY` (`gh secret set RELEASE_SIGNING_KEY < new.pem`, from a
   file you then shred). All later releases are signed with it.
4. Destroy the old private key.

Hosts that skip the bridge release refuse later updates with a message; they are fixed by running the current `get.sh` once.
If the old key is lost or leaked there is no safe bridge: announce it, make a new key, and have everyone reinstall with `get.sh`
from a copy of the repository verified out of band.
