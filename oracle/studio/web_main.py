"""Oracle — the hosted (web) server

Purpose:
    Starts Studio for the internet: every visitor in their own session (oracle.studio.hosting), Studio at / with the
    Oracle Agent in the GA step's Assistant panel (Chat | Agent). Configured by environment variables:

      PORT                    the port to listen on (the host sets it; 8000 by default)
      ANTHROPIC_API_KEY       the Claude key the agent uses
      ORACLE_ACCESS_CODE      the code visitors must enter (strongly recommended: without it anyone can spend the key)
      ORACLE_SECRET           a random string that signs the access cookie
      ORACLE_WORK_DIR         where visitors' drawings and projects are kept (a persistent disk)
      ORACLE_KEEP_DAYS        days a session is kept after its last visit (7)
      ORACLE_RUN_CAP_USD      the most one agent run may spend on Claude (8)

    Run locally:  python -m oracle.studio.web_main   (then open http://127.0.0.1:8000/)

Role in Oracle:
    The Dockerfile's command. The desktop launcher stays oracle.studio.__main__.
"""

from __future__ import annotations

import os


def main() -> None:
    import uvicorn
    from .server import create_app
    if not os.environ.get("ORACLE_ACCESS_CODE"):
        print("WARNING: ORACLE_ACCESS_CODE is not set: anyone who finds this server can run the agent on your API key.")
    app = create_app(hosted=True)
    app.state.sessions.start_sweeper()
    port = int(os.environ.get("PORT", "8000"))
    uvicorn.run(app, host="0.0.0.0", port=port, log_level="info", proxy_headers=True, forwarded_allow_ips="*")


if __name__ == "__main__":
    main()
