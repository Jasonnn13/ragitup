# 0063: RagItUp has the MIT license

- **Status:** accepted
- **Context:** Without a license, nobody else may use, copy or change the project, even when its repository is public. The parts it uses allow any choice ([licenses](../licenses.md)).
- **Decision:** The project has the MIT license. Its text is in `LICENSE` and in the image.
- **Why:** It is short and well known, and it asks others only to keep the license text. That suits a proof of concept that people should try and embed in their own applications.
- **Rejected alternatives:**
  - **AGPL 3.0:** people who offer a changed version would have to publish their changes, but many companies do not allow software with this license.
  - **Apache 2.0:** adds a patent grant, with a longer text and more to observe. This project has no patents.
- **Consequences:** Others may use the project in closed products and sell it, without giving anything back. Versions that are already published keep this license, even if a later version gets another one.
