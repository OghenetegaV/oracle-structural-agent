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

## Signing (removing "Windows protected your PC")

Windows shows that warning for any program that is not signed with a **code-signing certificate**. It also shows it for signed programs that have not yet been downloaded often enough to build a reputation. No change to Oracle's code can remove it. Only a certificate, issued to your office after its identity is checked, can.

The build signs `OracleSetup.exe` itself once a certificate is set up. Set one of these in the environment before you build; never put them in a file in the Oracle folder:

| You have | Set |
| --- | --- |
| A `.pfx` file (an OV certificate from DigiCert, Sectigo, GlobalSign, SSL.com …) | `ORACLE_SIGN_PFX` = its path, `ORACLE_SIGN_PASSWORD` = its password |
| A certificate on a USB token or in the Windows certificate store (OV or EV) | `ORACLE_SIGN_THUMBPRINT` = its SHA-1 thumbprint |
| Azure Trusted Signing (Microsoft's signing service, paid monthly) | `ORACLE_SIGN_DLIB` = the path of `Azure.CodeSigning.Dlib.dll`, `ORACLE_SIGN_METADATA` = your `metadata.json` |

It needs `signtool.exe`, from the Windows SDK (only its "Signing Tools" are needed). The build finds it there, or set `ORACLE_SIGNTOOL` to its path. Each signature is timestamped (`ORACLE_SIGN_TIMESTAMP`, DigiCert's server by default), so it stays valid after the certificate expires.

To sign a setup that is already built: `python packaging/build_installer.py --sign-only`.

What to expect:

- Once signed, Windows names your office as the publisher instead of "Unknown publisher".
- SmartScreen can still warn for a while after the first signed release, until enough people have run it. The reputation belongs to the certificate, so later versions signed with the same certificate are trusted sooner.
- Without a certificate the setup works just as well. Colleagues press **More info → Run anyway** once.
