# Project12

From zero to twelve: rebuild strength one day at a time. A free, source-available, mobile-first calisthenics platform designed around men 45+ and usable by anyone. Aim for sustainable strength, not perfection. Typical sessions 10–20 minutes; pull-up targets are personal goals, not promises.

## Specifications

- [Product](docs/PRODUCT.md)
- [Design](docs/DESIGN.md) · [Design handoff](docs/DESIGN-HANDOFF.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Training](docs/TRAINING.md)
- [Workout behavior](docs/WORKOUTS.md)
- [Data exchange](docs/DATA-EXCHANGE.md)
- [Health Connect](docs/HEALTH-CONNECT.md)
- [Optional features](docs/WELLNESS.md) · [Nutrition](docs/NUTRITION.md) · [Acceptance checklist](docs/ACCEPTANCE.md)
- [Community](docs/COMMUNITY.md)
- [Roadmap](docs/ROADMAP.md)
- [Reuse audit](docs/REUSE-AUDIT.md) · [Self-hosting](deploy/DEPLOY.md)

## Run locally

Python 3.12 and PostgreSQL. Create role and database `project12` with password `dev-only-local`, then:

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
```

```bash
P12_DEBUG=1 .venv/bin/python manage.py migrate && P12_DEBUG=1 .venv/bin/python manage.py load_catalog && P12_DEBUG=1 .venv/bin/python manage.py runserver
```

Emails print to the console in debug. Tests: `.venv/bin/pytest`.

Public code, private accounts and health data. Not a medical or rehabilitation service.

## License

Project12's original software is licensed under the [PolyForm Noncommercial License 1.0.0](LICENSE). You may study, run, adapt and share it for permitted noncommercial purposes under the license terms. Commercial exploitation (including selling a rebranded version or using the code to offer a commercial service) requires separate permission from the relevant copyright holder. Inquiries may be made through the Project12 contact page after launch.

This is source-available software, not OSI-approved open source. Third-party libraries, fonts and other components retain their respective licenses and notices; the Project12 license does not restrict rights those licenses independently grant. The software license does not grant rights to the Project12 name, logo, founder's likeness or third-party media. See the official [license terms](https://polyformproject.org/licenses/noncommercial/1.0.0) for their scope and exceptions.
