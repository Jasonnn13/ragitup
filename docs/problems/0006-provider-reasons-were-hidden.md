# 0006: A model that was down looked like a mistake of the user

- **Status:** solved
- **Symptom:** A PDF failed with `OpenRouter did not accept the request (HTTP 400). Try another model.` Choosing another default model did not help. Seen on 26 December 2026.
- **Root cause:** Both free search models of OpenRouter were down at their provider. One answered HTTP 400 with `DEGRADED function cannot be invoked`, the other did not answer at all. RagItUp did not show this text, and reported a model that does not answer as a wrong address. The knowledge base also kept its first search model.
- **Solution:** Show the provider's own explanation, say when a model did not answer in time, and allow another search model while there are no passages ([0021](../decisions/0021-search-model-changes-while-empty.md)).
- **Prevention:** Tests cover the error formats of the providers, slow models and the change of the search model.
