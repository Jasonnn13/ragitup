# 0070: The database refuses names that are taken

- **Status:** accepted
- **Context:** The app looked whether the name of a new knowledge base or assistant was free, and then saved it. Two requests at the same moment could both find it free ([0015](../problems/0015-two-things-with-one-name.md)). The unique indexes of the first version were dropped with [0045](0045-private-or-public.md), because a refusal would reveal the private names of others.
- **Decision:** Two unique indexes for each table. Among everything public, a name exists once. Among the private content of one owner, a name exists once. Upper and lower case count as the same, and several spaces count as one. The check in the app stays, because it also compares private with public names.
- **Why:** Only the database sees both requests. A person can always see what they are refused for: public names are visible to everyone, and private ones to their owner.
- **Rejected alternatives:**
  - **One index for the owner and the name:** someone who renames the public knowledge base of another person would learn which private names that person uses.
  - **A lock around the check:** it works only as long as every way to write a name remembers to take it.
  - **Names that are free for everyone:** lists for choosing knowledge would show the same name twice.
- **Consequences:**
  - The update adds a number to newer duplicates, as in "Handbook (2)". The oldest keeps its name. The name of an assistant is also shown to its visitors.
  - Something private cannot become public while something public has its name.
  - Whoever takes over the content of a deleted account gets a number after names that they use already.
  - One owner can still have a private and a public thing with one name, if someone else renames the public one, or if both are created at the same moment.
