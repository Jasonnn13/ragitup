# 0043: One team per installation, with admins and builders

- **Status:** accepted
- **Context:** Several people should build in the same app. Until now there was one account, which could do everything.
- **Decision:**
  - All accounts of an installation form one team.
  - Builders work with knowledge bases and assistants. Admins can do the same, and also manage accounts, models with their keys, Langfuse and backups.
  - The first account is an admin, and so are accounts from before the update. A change that would leave no admin who can sign in is refused.
  - People who only ask questions need no account. They use published assistants.
- **Why:** Keys cost money and backups contain everything, so few people should reach them. Everything else needs no rules to understand.
- **Rejected alternatives:**
  - **Several teams, as in RAGFlow:** every page would need a choice of team. A second installation separates two teams better, also their keys and costs.
  - **Permissions for each action:** more settings than people, and easy to set wrong.
  - **A role that can only ask and search:** useful, but nothing else depends on it. It is in the backlog.
- **Consequences:**
  - Builders choose among the models that admins added, and see their names but not their keys.
  - An admin who downloads a backup can read everything in it.
