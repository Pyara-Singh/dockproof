# Hosted release evidence

DockProof promotes an explicitly approved container image by digest. It checks the resolved image in Render and the revision served by the application before recording a deployment as live. [Hosted dashboard](https://dockproof-eta.vercel.app)

## Baseline release

On December 31, 2026, DockProof reviewed synthetic PR #1, requested a GitHub Actions build for the reviewed commit, verified the preview, and promoted the approved digest to staging. The GitHub Actions release artifact, DockProof approval, preview, and staging records all matched. The live staging endpoint independently returned the same revision. [Pull request](https://github.com/Pyara-Singh/PR2-demo/pull/1) · [GitHub Actions build](https://github.com/Pyara-Singh/PR2-demo/actions/runs/53004585265) · [Staging version](https://pr2-staging-dkbn.onrender.com/version)

| Verified value | Baseline |
| --- | --- |
| Commit | `731ded33d281d1f66781902caeacaf0a0e6222c5` |
| Image digest | `sha256:d998ad9e3b7a1311aef095b5cd5443617d5aabc9a474e57acd0a2f997010528b` |
| Preview request to verified ready | 4 min 3 sec |
| Staging promotion request to verified live | 56 sec |
| Preview expiration to verified placeholder | 43 sec |

The preview and staging timings are from the application’s recorded request and verification events for this single run. After preview expiry, the preview endpoint returned the placeholder revision `f522188f8fe3609f9d22e5f079c8a87478e8f837`. [Preview version](https://pr2-preview-dkbn.onrender.com/version)

## Second release and live rollback

On January 1, 2027 UTC, GitHub delivered PR #3’s webhook with HTTP 202. DockProof completed the hosted review, including base-versus-head testing. An authorized reviewer approved the change, deployed its preview, and separately approved the verified image digest for staging. The build artifact, the approval, and the image Render resolved in both environments matched. Both application endpoints returned the reviewed commit. [Second pull request](https://github.com/Pyara-Singh/PR2-demo/pull/3) · [GitHub Actions build](https://github.com/Pyara-Singh/PR2-demo/actions/runs/53092577193)

| Verification | Revision | Render resolved digest |
| --- | --- | --- |
| PR #3 preview and staging | `0a3eec6124a02ba2dc6c135663866a2250375827` | `sha256:4fbb73107dc62ddd42d16960e7116002b86160a71ff73f4380b3aaf7570d117d` |
| Staging after rollback | `731ded33d281d1f66781902caeacaf0a0e6222c5` | `sha256:d998ad9e3b7a1311aef095b5cd5443617d5aabc9a474e57acd0a2f997010528b` |

The rollback confirmation displayed the original revision and digest. DockProof submitted that exact image to Render and recorded the restore as the verified live staging deployment. A separate check of the public staging app returned HTTP 200 from `/healthz` and the baseline commit from `/version`. Both demo PRs remained unmerged. The version endpoint reflects current traffic and can change after this test. [Staging version](https://pr2-staging-dkbn.onrender.com/version)

| PR #3 test step | Request to verified outcome |
| --- | --- |
| Preview ready | 2 min 53 sec |
| Staging promotion live | 59 sec |
| Baseline restored and verified live | 41 sec |

Timings come from DockProof’s queued and verified events for this run, rounded to the nearest second. Render deployment IDs are `dep-dcrjaj7lot8c73faj9i0` for the preview, `dep-dcrjbm3l550s73atc7e0` for promotion, and `dep-dcrjc9h42hec73alp9b0` for restoration.


## Exact-commit release gate

On January 1, 2027 UTC, the hosted dashboard detected the required `dockproof-ci` check for
demo PR #4 at commit `603bcf096d82cde07251dc4ddd221fe93716b9b6`. GitHub Actions completed
the required test job and built the preview image from the same commit. The dashboard
showed a single release verdict and required a digest approval for staging. The previous
sections record the staging and rollback exercises that preceded this gate update.
[Demo PR](https://github.com/Pyara-Singh/PR2-demo/pull/4) · [Required CI job](https://github.com/Pyara-Singh/PR2-demo/actions/runs/53094475973/job/164413262760) · [Image build](https://github.com/Pyara-Singh/PR2-demo/actions/runs/53095277877)

Render resolved the preview to
`sha256:1c6ce4c712c3f8f6660f06e8fa460ba04baa772ee683506095ee6551ca3abefc`.
Independent requests to the preview returned `{"ok": true}` from `/healthz`
and the exact PR head from `/version`.
[Render deploy](https://dashboard.render.com/web/srv-dcp9s4ajnfac73cjisi0/deploys/dep-dcrjni7lot8c73fc1prg) · [Preview version](https://pr2-preview-dkbn.onrender.com/version)

The automated release test exercises preview, digest approval, staging, and rollback.
It also verifies that failed or unavailable CI blocks approval, that a result for a
different commit is rejected, and that failure after queueing blocks the worker before
it submits a staging deploy.

## Live staging and rollback with the current gate

On January 1, 2027 UTC, DockProof ran demo PR #4 through a fresh live preview, explicit
digest approval, staging promotion, and rollback. The required `dockproof-ci` job passed
for the exact head commit. DockProof recorded the fresh CI and live preview checks before
submitting the approved digest to Render. The public staging endpoint independently returned
the candidate commit and HTTP 200 health during promotion, then the baseline commit and
HTTP 200 health after rollback.

| Operation | Verified revision | Render resolved image digest | Request to verification |
| --- | --- | --- | --- |
| [Preview](https://dashboard.render.com/web/srv-dcp9s4ajnfac73cjisi0/deploys/dep-dcrqaacs728c73dl5c2g) | `603bcf096d82cde07251dc4ddd221fe93716b9b6` | `sha256:a4daed826734c6b6ffd9d9dd924516a1de93853dd9391af160bf20c8673686de` | 3 min |
| [Staging promotion](https://dashboard.render.com/web/srv-dcp9s4ajnfac73cjisk0/deploys/dep-dcrqfmqvcj2c73867p40) | `603bcf096d82cde07251dc4ddd221fe93716b9b6` | `sha256:a4daed826734c6b6ffd9d9dd924516a1de93853dd9391af160bf20c8673686de` | 68 sec |
| [Staging rollback](https://dashboard.render.com/web/srv-dcp9s4ajnfac73cjisk0/deploys/dep-dcrqgc740ujc73a0j0j0) | `731ded33d281d1f66781902caeacaf0a0e6222c5` | `sha256:d998ad9e3b7a1311aef095b5cd5443617d5aabc9a474e57acd0a2f997010528b` | 42 sec |

Timings are rounded from DockProof's queued and verified events. The staging rollback
took **41.82 seconds** and left staging on the same baseline digest recorded before the
test. This run used the existing free services and operator-hosted worker.

[Demo PR #4](https://github.com/Pyara-Singh/PR2-demo/pull/4) ·
[Required CI job](https://github.com/Pyara-Singh/PR2-demo/actions/runs/53094475973/job/164413262760) ·
[Candidate image build](https://github.com/Pyara-Singh/PR2-demo/actions/runs/53142629668) ·
[Staging version](https://pr2-staging-dkbn.onrender.com/version)

## Live rehearsal after the staging history fix

On January 1, 2027 UTC, the hosted dashboard and API ran the staging history fix
from commit `b6fdc5e`.
GitHub delivered the opened event for demo PR #5, and `dockproof-ci` passed for its
exact head commit. The preview served that revision. A human approved the image
digest, and DockProof verified CI and the live preview again before promoting
the same image to staging. [Deployed fix](https://github.com/Pyara-Singh/dockproof/commit/b6fdc5e57dc5986acef4fa1494896b42ea0b9249)

| Operation | Verified revision | Render resolved image digest | Request to verification |
| --- | --- | --- | --- |
| [Preview](https://dashboard.render.com/web/srv-dcp9s4ajnfac73cjisi0/deploys/dep-dcrvcenb9u1s73bu6t90) | `01d0152b91ed0ddd2f0882dc22bab227b65ca782` | `sha256:6ca672a85ff6404d7e0bd9b83f8f876b2d730ae7c920a8626dc47e5863202ae2` | 245.92 sec |
| [Staging promotion](https://dashboard.render.com/web/srv-dcp9s4ajnfac73cjisk0/deploys/dep-dcrvg7qjnfac73a757sg) | `01d0152b91ed0ddd2f0882dc22bab227b65ca782` | `sha256:6ca672a85ff6404d7e0bd9b83f8f876b2d730ae7c920a8626dc47e5863202ae2` | 66.76 sec |
| [Staging rollback](https://dashboard.render.com/web/srv-dcp9s4ajnfac73cjisk0/deploys/dep-dcrvgvijnfac73a77cp0) | `731ded33d281d1f66781902caeacaf0a0e6222c5` | `sha256:d998ad9e3b7a1311aef095b5cd5443617d5aabc9a474e57acd0a2f997010528b` | 45.49 sec |

The public staging endpoint independently served the candidate and then the
baseline, with `{"ok": true}` from `/healthz` in both cases. Render resolved the
rollback to the same digest staging used before the test. Timings come from
DockProof's queued and verified events. The rehearsal used the existing free
services and operator-hosted worker. [Demo PR #5](https://github.com/Pyara-Singh/PR2-demo/pull/5) ·
[Required CI job](https://github.com/Pyara-Singh/PR2-demo/actions/runs/53182741633/job/164689971824) ·
[Candidate image build and manifest](https://github.com/Pyara-Singh/PR2-demo/actions/runs/53183462384)

An isolated local test simulated a staging deployment failure while the previous release
stayed healthy. Reloading the review still showed the failed attempt, its
reason, and the verified fallback. All 39 automated tests passed, along with
GitHub's PostgreSQL and frontend build jobs. [Fix CI](https://github.com/Pyara-Singh/dockproof/actions/runs/53182336472)
