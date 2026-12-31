/**
 * Picks the next version, updates the release files and writes release notes.
 *
 * Run it in a pull request to prepare a release. After the merge it finds the
 * version in the changelog and changes no file, so that nothing has to be pushed
 * to a protected main.
 */
import { execFileSync } from "node:child_process";
import { appendFileSync, readFileSync, writeFileSync } from "node:fs";

const CHANGELOG_PATH = "CHANGELOG.md";
const MANIFEST_PATH = "custom_components/home_power_ledger/manifest.json";
const UNRELEASED = "## Unreleased\n";

function parseVersion(version) {
  const match = /^(\d+)\.(\d+)\.(\d+)$/.exec(version);
  if (!match) {
    throw new Error(`${version} is not a version like 1.2.3.`);
  }
  return match.slice(1).map(Number);
}

function compareVersions(a, b) {
  const [x, y] = [parseVersion(a), parseVersion(b)];
  return x[0] - y[0] || x[1] - y[1] || x[2] - y[2];
}

function releasedVersions() {
  return execFileSync("git", ["tag", "--list", "v*"], { encoding: "utf8" })
    .split("\n")
    .map((tag) => tag.trim().slice(1))
    .filter((version) => /^\d+\.\d+\.\d+$/.test(version));
}

/**
 * The manifest's version, unless it is already released; then the next minor.
 * Setting the manifest to an unreleased version in a pull request releases
 * exactly that version, which is how to make a patch or major release.
 */
function nextVersion(current, released) {
  const latest = released.sort(compareVersions).at(-1);
  if (!released.includes(current)) {
    if (latest && compareVersions(current, latest) <= 0) {
      throw new Error(
        `manifest.json declares ${current}, which is not above the latest release ${latest}.`,
      );
    }
    return current;
  }
  const [major, minor] = parseVersion(latest);
  return `${major}.${minor + 1}.0`;
}

/**
 * The changelog with its Unreleased notes moved under a dated version
 * heading, and those notes. A release with no notes (only internal changes)
 * says so, rather than leave an empty heading.
 */
function moveUnreleased(changelog, version, date) {
  const start = changelog.indexOf(UNRELEASED);
  if (start === -1) {
    throw new Error("CHANGELOG.md must contain an Unreleased section.");
  }
  const from = start + UNRELEASED.length;
  const end = changelog.indexOf("\n## ", from);
  const notes =
    changelog.slice(from, end === -1 ? undefined : end).trim() ||
    "- Internal changes only.";
  const rest = end === -1 ? "" : changelog.slice(end);
  return {
    changelog: `${changelog.slice(
      0,
      from,
    )}\n## [${version}] - ${date}\n\n${notes}\n${rest}`,
    notes,
  };
}

/** The notes of a version that a pull request has prepared already. */
function preparedNotes(changelog, version) {
  const heading = `\n## [${version}]`;
  const start = changelog.indexOf(heading);
  if (start === -1) {
    return null;
  }
  const from = changelog.indexOf("\n", start + 1);
  const end = changelog.indexOf("\n## ", from);
  return changelog.slice(from, end === -1 ? undefined : end).trim();
}

function release() {
  const manifest = JSON.parse(readFileSync(MANIFEST_PATH, "utf8"));
  const version = nextVersion(manifest.version, releasedVersions());
  const changelog = readFileSync(CHANGELOG_PATH, "utf8");
  let notes = preparedNotes(changelog, version);
  if (notes === null) {
    const date = new Date().toISOString().slice(0, 10);
    const moved = moveUnreleased(changelog, version, date);
    notes = moved.notes;
    writeFileSync(CHANGELOG_PATH, moved.changelog);
    manifest.version = version;
    writeFileSync(MANIFEST_PATH, `${JSON.stringify(manifest, null, 2)}\n`);
  }
  writeFileSync("RELEASE_NOTES.md", `${notes}\n`);

  const output = process.env.GITHUB_OUTPUT;
  if (output) {
    appendFileSync(output, `tag=v${version}\n`);
  }
  console.log(`Releasing v${version}`);
}

release();
