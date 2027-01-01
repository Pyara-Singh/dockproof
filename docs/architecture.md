# Architecture decisions

## Control plane

The FastAPI API verifies GitHub webhook signatures, registers the exact PR revision and
writes release requests to PostgreSQL. The dashboard reads revisions, gate decisions,
and deployment events through the API. The release worker uses scoped credentials to
dispatch image builds and deploy exact digests to Render.

## Release gate

GitHub Actions must report a successful result for every configured job on the PR head
SHA. The API checks GitHub before approving a digest and again before queuing staging.
The worker rechecks the current revision and CI before submitting to Render.

The preview binds the commit to a digest. Confirmation shows that digest. The approval
is tied to the review snapshot and preview assignment, and requires a current, unexpired
preview. Audit events record the CI runs and each released image. Existing evidence
records remain readable.

## Release execution

PostgreSQL records submission intent before each provider call. The worker verifies
the provider's resolved digest and the application's live revision. When a network
response is lost, the worker reconciles against the providers before retrying. Rollback
deploys a previously verified staging digest and checks the restored version.

The local Coding Agent follows a separate workflow for drafting changes on a branch.
