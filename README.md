# c64u-rebuild

```
    **** C64U-REBUILD 1.2.1 ****

 8846056 BYTES IDENTICAL  0 BYTES DIFFER

READY.
LOAD "1.2.1 SOURCE",8

SEARCHING FOR 1.2.1 SOURCE
?FILE NOT FOUND  ERROR
READY.
```

A source tree that compiles to the official Commodore 64 Ultimate firmware 1.2.1, byte for byte.

## Why this exists

The C64 Ultimate firmware is built from Gideon Zweijtzer's [1541ultimate](https://github.com/GideonZ/1541ultimate), which is licensed under GPL-3.0 and contains the work of many outside contributors. Source matching the 1.1.0 release was public. Source for 1.2.0 and 1.2.1 is not. Commodore was asked for it through their contact form on 2026-11-25. The answer:

<img src="rebuild/commodore-reply.png" alt="Reply from Commodore: The source code: we have no plans on releasing this." width="380">

Without that source it is hard for C64 Ultimate owners to contribute to Gideon's open source repository: they cannot build the firmware their machine runs, so a change cannot be tested on top of it.

So the source was rebuilt from what is public:

1. Gideon's repository at the commit the official build was made from.
2. The Commodore product layer from the public 1.1.0 tag, moved onto that commit.
3. The rest read out of the official update file, until the build came out identical.

The result shows two things. The firmware people run can be reproduced from public code plus a small reconstruction. And the part that was never published is small.

## The result

A clean build of tag `c64u-1.2.1-official` produces:

| File | Bytes | SHA-256 |
|---|---|---|
| `update.ue2` | 8,846,020 | `62fa562adf832d5f59b87b1e01d36f5aec0e803ac9a7f48c0682c1875f3a3d98` |
| `update.cfw` | 8,846,056 | `d1a9242d00fdce4534fdad78443d95860086e11eeb6f38acb1d9fb9f3bab9c15` |

These are the checksums of the files inside the official `c64u_v1.2.1.zip`. Everything in the update file is covered: both FPGA images (taken from the repository as they are), the application, the updater program, the web page and the Wi-Fi module firmware.

## How much Commodore's tree differs from Gideon's

The official 1.2.1 is Gideon's master as of commit `cbe934e7` (2026-10-06) plus a product layer. The whole layer, `git diff c64u-1.2.1-gideon c64u-1.2.1-official`, is 42 files with 2,917 added and 19 removed lines:

| Part | Commit | Files | Lines |
|---|---|---|---|
| Already public in tag 1.1.0 | `d6877355` | 25 | +2,474 / -15 |
| Never published, reconstructed from the binary | `8790ebe3` | 17 | +333 / -10 |
| Upstream code the official build does not have | `2806e43d` | 7 | +49 / -1 |
| Updater and web page texts | `8876457d` | 5 | +70 / -2 |

How to read the numbers:

- 2,196 of the lines that were already public are three drivers copied as they are from 1.1.0: the LED strip, the keyboard lighting and the launcher menu.
- 213 of the added lines are `#if` / `#else` / `#endif` lines. Those are ours, added so that one tree can build both firmwares.
- What was never published comes to about 400 lines with our gate lines, or roughly 300 lines of actual code. It is menu ordering and page names, colour schemes, a help footer, the SHIFT LOCK indicator, a "Programmatic" LED mode, a few renamed texts and the version number.
- The third row is not code Commodore wrote. It is upstream code their tree lacks, such as the network list in the file browser.

The changes that mark the base commit are by outside contributors, and the official changelog lists them as 1.2.1 fixes.

## Layout

| Ref | What it is |
|---|---|
| tag `c64u-1.2.1-base` | Gideon's commit `cbe934e7`, untouched |
| branch `master` | The base plus our tooling. Nothing release specific |
| tag `c64u-1.2.1-gideon` | `master` plus the build stamps of the official 1.2.1. Builds Gideon's stock firmware |
| tag `c64u-1.2.1-official` | Adds the four commits of the product layer. Builds the official files |
| branch `c64u/1.2.1` | The line that carries both tags |

The version numbers are Commodore's. Gideon's own version at the base commit is 3.15.

## Building

Docker is the only requirement. From the repository root:

```sh
git submodule update --init
docker run --rm -v "$(pwd)":/__w ghcr.io/gideonz/riscv:latest make u64ii
sha256sum update.ue2 update.cfw
```

The tree has to be mounted at `/__w`. The Wi-Fi module firmware carries a hash that depends on the build directory, and the official build ran in `/__w/commodore/commodore`; the Makefile copies the module sources there.

The same checkout builds Gideon's stock firmware:

```sh
docker run --rm -v "$(pwd)":/__w ghcr.io/gideonz/riscv:latest make u64ii COMMODORE=0
```

Switching the flag needs a clean build. The stock result is identical to a build of `c64u-1.2.1-gideon`.

To compare a build with the official file function by function, download `c64u_v1.2.1.zip` from commodore.net, unpack it into `rebuild/official/` (that folder is ignored by git; only the checksums are tracked) and run:

```sh
python3 -I rebuild/compare.py rebuild/official/update_1.2.1.ue2 \
    target/u64ii/riscv/ultimate/result/ultimate.app \
    target/u64ii/riscv/ultimate/output/ultimate.map --strict
```

## What is ours and what is not

The official bytes prove what the code does. They say nothing about how Commodore's source is written.

Fixed by the binary, so not ours: every string, number and table, the order of operations and the structure of the reconstructed functions.

Ours:

- Every `#if COMMODORE` gate beyond the ones in 1.1.0, and the make variable behind them. Commodore's tree very likely has this code without gates.
- Every name we had to make up for a function, variable or file in the reconstructed part.
- Comments and layout of the reconstructed code.
- The tooling in `rebuild/` and the two hooks that make the build reproducible.

The official update files themselves are not in the repository.

## A later release

The same route again: find the upstream commit the new firmware was built from, branch from it, bring the tooling over from `master`, read the build stamps out of the official file, carry the product layer over and work down what `compare.py` reports.

## Licence and credits

GPL-3.0, like the code it is built from; see `LICENSE.txt`. The firmware is the work of Gideon Zweijtzer and the contributors listed in `AUTHORS.txt` and in the git history. The product layer in tag 1.1.0 was published by its authors under the same licence. The reconstruction and the tooling were done by Jusii and are offered under GPL-3.0 as well.

Commodore, C64 and related names are trademarks of their owners. They appear here because they are in the firmware.

The original readme of the upstream project is `README.txt`.
