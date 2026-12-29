# 0008: PyTorch refused the models that read scans

- **Status:** solved
- **Symptom:** RapidOCR stopped with `UnpicklingError: Cannot use weights_only=True with a checkpoint that is not in the zipfile format` when it opened its model files.
- **Root cause:** The files have the format from before PyTorch 1.6. PyTorch opens it only with `weights_only=False`, which also runs code from the file.
- **Solution:** A loader that accepts only the two types a list of numbers needs ([0036](../decisions/0036-rapidocr-for-scans.md)). Converting the files did not work, because RapidOCR compares their checksums.
- **Prevention:** A test checks that model files with code are refused, in the old and the new format. Other tests read scans with the real models.
