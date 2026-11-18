# Sharing Oracle Studio: the installer

## Making `OracleSetup.exe`

On this computer, in the Oracle folder:

```
python packaging/build_installer.py
```

It takes a few minutes and writes `packaging/dist/OracleSetup.exe`. Send that one file: by Google Drive, OneDrive, WeTransfer, or a USB stick. It is too big for most email.

Build it again whenever Oracle has changed, and send the new one. Installing it over an earlier version updates Oracle and keeps the user's projects, drawings and API key.

### What goes in

- **Python:** its own copy, with Oracle's packages. It needs no Python on the other computer and changes nothing there.
- **Oracle's files, exactly as they are here:** the code, templates, skills, web interface, logos and the user guide.

### What never goes in

- your `.env` (your API key);
- your projects, drawings, outputs and logs;
- the tests;
- the office's sample drawings (`sample_details_dwg`).

## What the other person does

1. Double-click `OracleSetup.exe` and press **Yes**.
   - Windows may say "Windows protected your PC", because the installer is not signed by a certificate. Press **More info**, then **Run anyway**.
2. Wait about a minute while it unpacks.
3. It installs for that Windows user only, in `%LOCALAPPDATA%\Programs\Oracle Studio`. No administrator is needed.
4. It adds an **Oracle Studio** icon to the desktop and to the Start menu, with "How to use" and "Uninstall" beside it.
5. The first time Oracle opens, it asks for **their own Anthropic API key** (console.anthropic.com).

They also need, installed separately:

- **ODA File Converter**, free, from opendesign.com. Oracle uses it to read DWG drawings.
- **STAAD.Pro**, their own licence from Bentley, for the analysis and design.

The installer checks for both and says if either is missing.

## Uninstalling

Use Start menu → Oracle Studio → Uninstall Oracle Studio, or Settings → Apps. It asks whether to keep the user's projects, drawings and API key.
