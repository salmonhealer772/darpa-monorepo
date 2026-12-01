# tests/

End-to-end test scripts + findings for the email-upload flow (clientco + Close). Each test picks ONE real booking/deal, hashes the email, uploads to Google Data Manager + Meta CAPI, and confirms the conversion ("the tag") landed.

- `test_clientco_upload.py` / `FINDINGS-clientco.md`
- `test_close_upload.py` / `FINDINGS-close.md`
