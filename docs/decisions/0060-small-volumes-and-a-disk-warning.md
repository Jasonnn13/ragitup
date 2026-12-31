# 0060: Small volumes in the file storage, and a warning from the app's own disk

- **Status:** accepted
- **Context:** SeaweedFS divides the free space into volumes of up to 30 GB. On a small disk only a few fit, the bucket takes all of them, and saving a file then waits forever ([problem 0007](../problems/0007-file-storage-stops-on-a-small-disk.md)). When a disk is really full, files are refused with an error that says nothing about the disk, and PostgreSQL can stop.
- **Decision:**
  - Volumes have 256 MB.
  - The Overview page warns admins when less than 2 GB or 3% of the disk is left, whichever is more. The app measures the disk with its own data folder.
  - If the storage answers with an error of its own, the message says that the disk may be full.
- **Why:**
  - In a trial with 6 GB, 256 MB worked for new files, after a restart and until 1 GB was left. 1,024 MB did not work.
  - SeaweedFS stops writing when 1% of the disk is free, or when no further volume fits. The warning comes before both.
  - With Docker Compose, all data is on one disk, so the app can measure it without asking another service.
- **Rejected alternatives:**
  - **Volumes of 64 MB:** also worked, but a large installation would have four times as many, and each needs some memory.
  - **Ask SeaweedFS how much space is left:** exact, but its status page has no password, so it is not open to the app.
  - **Refuse files in the app before the disk is full:** the storage already does it, and one more limit could be wrong.
- **Consequences:**
  - The change takes effect when the storage is started again. Existing files stay where they are.
  - In Docker Desktop, the app sees the size of a virtual disk and not the space of the computer, so the warning can come too late or never.
