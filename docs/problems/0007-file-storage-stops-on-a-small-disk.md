# 0007: The file storage stops accepting files on a small disk

- **Status:** open
- **Symptom:** In a test container with 5.8 GB of space, saving a file waited until the request timed out, although almost all of the space was free. SeaweedFS logged `create 7 volume, created 5: Not enough data nodes found!` and `metadata log write failed ... failed to find writable volumes for collection`.
- **Root cause:** SeaweedFS divides the free space into volumes when it starts. With little space there are only a few, and the bucket takes all of them. None is left for the log of its own changes, so it blocks after some time.
- **Solution:** none yet for the app. Starting the test container with `-master.volumeSizeLimitMB=64` makes more and smaller volumes, and the tests pass again. The same option with a larger value could go into `docker-compose.yml`, but it has not been tried with existing files. How much free space is enough is not known. In Docker Desktop, SeaweedFS sees the limit of the virtual disk (about 1 TB) and not the free space of the computer, so there it makes enough volumes, but does not notice when the real disk gets full.
- **Prevention:** none yet.
