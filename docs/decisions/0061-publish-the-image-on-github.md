# 0061: GitHub publishes a ready-made image for each version tag

- **Status:** accepted
- **Context:** On the first start, testers need the source code, and Docker builds the image for several minutes ([0009](0009-docker-compose.md)). A ready-made image needs neither, but it contains the source code, so it must not appear before the project owner wants that.
- **Decision:**
  - Pushing a tag such as `v0.1.0` makes GitHub build the image and publish it as `ghcr.io/jasonnn13/ragitup`, with the version and with `latest`. Nothing else publishes it.
  - `docker-compose.yml` names this image and still has the instructions to build it. Docker downloads the image if it exists, and otherwise builds it.
  - The actions in the workflows are fixed to exact commits.
- **Why:**
  - One file works for testers without the source code and for people who cloned the repository.
  - GitHub's registry needs no other account and no saved password. While the repository is private, a published image is private too.
  - A changed or hijacked action cannot run in the project before someone updates its commit.
- **Rejected alternatives:**
  - **A second Compose file for testers:** two files that have to stay the same.
  - **Publish every push to `main`:** testers would get unfinished work, and the image would appear without a decision.
  - **Docker Hub:** better known, but needs an account, a saved token and a limit on downloads.
- **Consequences:**
  - After a change to the code, developers have to run `docker compose up --build`. Without it, the image that is already there is used. This was so before.
  - The image is only for computers with Intel or AMD processors. On others, such as Macs with Apple chips, Docker has to emulate them or build the image itself.
