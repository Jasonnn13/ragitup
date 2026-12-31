# 0007: The file storage stops accepting files on a small disk

- **Status:** solved
- **Symptom:** In a test container with 5.8 GB of space, saving a file waited until the request timed out, although almost all of the space was free. SeaweedFS logged `create 7 volume, created 5: Not enough data nodes found!` and `metadata log write failed ... failed to find writable volumes for collection`.
- **Root cause:** SeaweedFS divides the free space into volumes when it starts. With little space there are only a few, and the bucket takes all of them. None is left for the log of its own changes, so it blocks after some time.
- **Solution:** `docker-compose.yml` starts SeaweedFS with `-master.volumeSizeLimitMB=256`, so even a small disk has room for many volumes ([0060](../decisions/0060-small-volumes-and-a-disk-warning.md)). With 6 GB, the errors in its log are gone, and files can still be added after a restart. With 1,024 MB they came back. Files that were saved with the old size can still be read after the change.
- **Prevention:** admins see a warning on the Overview page before the disk is full. The test containers in [development.md](../development.md) use the same option.
