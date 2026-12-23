# Oddelené lokálne webové UI (`interfaces/web/`)

- **Zero-core závislosť:** Jadro `agent_suite` neobsahuje FastAPI ani webové balíky.
- **Prísna hranica:** Endpointy volajú výhradne `SuiteOrchestrator` (a pri standalone analýze recenzií `ReviewAnalystAgent`).
- **Lokálne použitie:** Viažte len na `127.0.0.1` (žiadne vystavenie do internetu).