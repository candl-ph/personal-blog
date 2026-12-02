# Legacy Fieldnotes (Flask CMS)

This directory is the previous self-hosted blog: a Python 3.13 Flask + SQLite app that ran on homelab1 as `personal-blog-web-1` / `personal-blog-publisher-1`.

It was **moved here instead of deleted** so the application source stays easy to run or inspect, while the repository root is now Ghost deploy config. Production SQLite still lives in Docker volumes `personal-blog-data` and `personal-blog-config` on homelab1. Ghost does not mount those volumes; they are a backup until Chris decides to archive them.

Do not point the production compose at this folder. To run Fieldnotes locally, use this directory as the build context (`docker compose` / `Dockerfile` paths are relative to here). Do not run `docker compose down --volumes` against the old production project if those named volumes still hold writing you care about.
