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

## Second release and rollback

GitHub delivered PR #3’s webhook with HTTP 202. DockProof completed its hosted review for commit `0a3eec6124a02ba2dc6c135663866a2250375827`, including the required base-versus-head checks. The hosted review still awaited approval when this evidence was captured. Live promotion of the second release and restoration of the baseline remain to be verified. [Second pull request](https://github.com/Pyara-Singh/PR2-demo/pull/3)
