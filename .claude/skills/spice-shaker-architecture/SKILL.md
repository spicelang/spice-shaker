---
name: spice-shaker-architecture
description: Orientation map of Spice Shaker, the Spice package manager — the module layout of `src/` (driver → commands → installer → registry/archive, lockfile model; the manifest model from the `manifest` package and version constraints from the `semver` package), how `install`/`sync`/`update` resolve and install packages, the format spec in `media/manifest-spec.md`, and the contracts with the Spice Rack registry and the `github`, `manifest` and `semver` packages. Use when navigating the code, deciding where a change belongs, or changing the manifest/lock format or resolution rules.
---

# Spice Shaker architecture

Spice Shaker is written in Spice and is itself a Spice package: its manifest is `src/spice.toml`, its lock file
`src/spice.lock`, and its dependencies (the [github](https://github.com/spicelang/packages/tree/main/packages/github),
[manifest](https://github.com/spicelang/packages/tree/main/packages/manifest) and
[semver](https://github.com/spicelang/packages/tree/main/packages/semver) and [targz](https://github.com/spicelang/packages/tree/main/packages/targz) packages) are installed to
`src/spice_packages/` (imports cannot leave the directory of the importing file, so the packages live below `src/`).

**`media/manifest-spec.md` is the specification** of `spice.lock`, checksums, resolution and the commands. The format of
`spice.toml` (tables, names, validation, comment-preserving editing) is specified and implemented by the `manifest` package.
Behavior changes go into the spec in the same PR.

## Module map (`src/`)

| File | Role |
|------|------|
| `main.spice` | Entry point, hands `argv` to the `Driver` |
| `driver.spice` | CLI definition with `std/io/cli-parser`: subcommands, options, flags; `SHAKER_VERSION` |
| `commands.spice` | One `run*` function per command (`runInit`, `runInstall`, `runSync`, `runUpdate`, `runUninstall`, `runList`, `runSearch`, `runInfo`), each returns the exit code |
| `installer.spice` | `Installer`: breadth-first resolution over manifests, compiler version check (`spice` constraint), pruning of unreachable packages, symlinks for path dependencies |
| `registry.spice` | `Registry` client for the Spice Rack JSON API (`SPICE_RACK_URL` overrides the default) and GitHub commit resolution through the `github` package (`import "spice_packages/github/github" as gh`) |
| `archive.spice` | Download and unpack `.tar.gz` archives with the `targz` package (also a subdirectory for monorepo packages), list the files, `sha256-tree:` checksums |
| `lockfile.spice` | `Lockfile` / `LockEntry`: parse, serialize (`TomlSerializer`), load/save `spice.lock` |
| `util.spice` | The package dir rule (`isValidPackageDir`), string helpers, file system operations through external programs |
| `manifest` package | `Manifest` / `Dependency` model, validation, comment-preserving editing (`manifest.spice`), `loadManifest` / `saveManifest` (`manifest-file.spice`), the name rules (`isValidPackageName`, `isValidRegistryName`, GitHub names, refs) |
| `tests.spice` | Imports every module so `spice test src/tests.spice` runs all `#[test]` functions |

## How a command runs

`install <pkg>`: validate the request → edit `spice.toml` with `Manifest.setDependency` of the `manifest` package (verified by re-parsing) → the
`Installer` resolves the manifest breadth-first (first requirement per name wins, a different source for a name is
an error, an unsatisfied constraint a warning) → registry packages: versions from `/api/v1/packages/{name}`, archive
from `.../versions/{version}/download`, only the reported `path` subdirectory is unpacked; GitHub packages: ref →
commit via the GitHub API, archive from `codeload.github.com`; path packages: symlink (junction on Windows) → checksum
→ `finish` prunes unreachable packages and writes `spice.lock`, also after a failure.

`sync` keeps locked versions/commits while they still satisfy the manifest; `update` ignores the lock
(`preferLocked = false`).

## Safety rules in the code

- Everything that ends up in a path or a command line passes a validator from `util.spice` or the `manifest` package first.
- External programs (platform tools for removing directories and creating links) get their arguments directly,
  never through a shell.
- The `targz` package fails an archive with `..` or absolute paths before it writes anything and skips links; archives are limited to 256 MiB (`MAX_ARCHIVE_SIZE`), unpacked to 512 MiB (`MAX_UNPACKED_SIZE`).

## Cross-repo contracts

- **Spice Rack** ([spicelang/spice-rack](https://github.com/spicelang/spice-rack)) serves the JSON API and reads the
  `spice.toml` of each release.
- **`manifest` package** ([spicelang/packages](https://github.com/spicelang/packages)): the format of `spice.toml`, shared
  with Spice Rack and the compiler, imported as `spice_packages/manifest/manifest` (and `.../manifest-file` for file
  access). A change to the format is made in the package, released, and then bumped here.
- **`semver` package** ([spicelang/packages](https://github.com/spicelang/packages)): versions and constraints (`^`,
  `~`, `1.2.x`, ranges, `*`) and `pickBestVersion`, imported as `spice_packages/semver/semver`. It implements the
  constraint syntax of `media/manifest-spec.md`; a change to that syntax is made in the package, released, and then
  bumped here.
- **Released Spice Shaker**: Shaker cannot install its own dependencies before it is built, so a released Shaker
  (`.github/actions/setup-spice-shaker` in CI, the one on the `PATH` for `build.py`) installs them. A change to the
  lock format or the checksum definition has to stay readable by that release, or bump the pinned release first.
- **`github` and `semver` packages** ([spicelang/packages](https://github.com/spicelang/packages)): bump them in
  `src/spice.toml`, then regenerate `src/spice.lock` with a built Shaker (`cd src && ../build/spice-shaker update`),
  never by hand.
