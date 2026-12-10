# Public portfolio release review

Reviewed the private repository on December 9, 2026. The review candidate builds on pull request #8. The release target is a fresh source snapshot with a new Git history. Keep the original repository, pull requests, and interview preparation private.

| Area | Finding | Release decision |
| --- | --- | --- |
| Dependencies | The scan against main found 60 advisories across Pillow 12.3.0 and pypdf 6.19.0. | Use the updated pins from PR #8 and require a passing audit on the final candidate. |
| Secrets and history | A targeted pattern review of available branch, tag, and PR history found no matching API keys or private keys. Historical commits contain interview material. | Run the full secret scan and release only a clean snapshot. |
| PDF and artwork | The technical PDF contained 11 pages, no attached files, and no matched local paths or email addresses in extracted text. The banner has no active elements or external references. | The source snapshot includes the SVG and PDF build source. The generated PDF stays private unless separately approved. |
| Licensing | The repository has no project license. | The owner must choose a license and confirm rights to the material and any required notices before release. |
| Runtime claims | Offline behavior and Temporal recovery have test evidence. Live OpenAI behavior is unverified. | Preserve the offline and synthetic labels and keep live claims qualified. |

## Inspect the exact source candidate

Run the staging script from the private repository after committing the candidate changes.

```bash
candidate="$(mktemp -d)/source"
python3 scripts/stage_public_candidate.py --output "$candidate" > "$candidate.sha256"
```

The manifest records the included paths and hashes. The stage process copies allowlisted files from the selected commit, checks local Markdown links, and excludes private preparation, runtime data, and Git history. Review the resulting files and manifest alongside the candidate's CI and dependency scan.

Before publication, add the chosen license to the candidate allowlist, regenerate the candidate and manifest, and obtain the owner's explicit approval for those exact files and the destination. Release from a fresh checkout created from that approved snapshot.
