-- A model that describes pictures.
ALTER TABLE default_model
    DROP CONSTRAINT default_model_type_check,
    ADD CONSTRAINT default_model_type_check
        CHECK (type IN ('llm', 'embedding', 'rerank', 'picture'));
ALTER TABLE provider_model
    DROP CONSTRAINT provider_model_type_check,
    ADD CONSTRAINT provider_model_type_check
        CHECK (type IN ('llm', 'embedding', 'rerank', 'picture'));
