# Project12

From zero to twelve: rebuild strength one day at a time. A free, open-source, mobile-first calisthenics platform designed around men 45+ and usable by anyone. Aim for sustainable strength, not perfection. Typical sessions 10–20 minutes; pull-up targets are personal goals, not promises.

## Specifications

- [Product](docs/PRODUCT.md)
- [Design](docs/DESIGN.md) · [Design handoff](docs/DESIGN-HANDOFF.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Training](docs/TRAINING.md)
- [Workout behavior](docs/WORKOUTS.md)
- [Data exchange](docs/DATA-EXCHANGE.md)
- [Health Connect](docs/HEALTH-CONNECT.md)
- [Roadmap](docs/ROADMAP.md)
- [Reuse audit](docs/REUSE-AUDIT.md) · [Deploy runbook](deploy/DEPLOY.md)

## Run locally

Python 3.12 and PostgreSQL. Create role and database `project12` with password `dev-only-local`, then:

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
```

```bash
P12_DEBUG=1 .venv/bin/python manage.py migrate && P12_DEBUG=1 .venv/bin/python manage.py load_catalog && P12_DEBUG=1 .venv/bin/python manage.py runserver
```

Emails print to the console in debug. Tests: `.venv/bin/pytest`.

Public code, private accounts and health data. License and domain pending owner decision. Not a medical or rehabilitation service.
