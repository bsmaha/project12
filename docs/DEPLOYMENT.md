# Deployment architecture

Use a dedicated unprivileged service account and PostgreSQL role, Gunicorn on loopback, and an HTTPS reverse proxy. Keep the checkout, virtual environment, environment file, backups and private downloads outside publicly served paths. Validate the proxy trust boundary and allowed hosts, and verify email sender authorization. Avoid affecting any unrelated application on a shared host.

See the [self-hosting guide](../deploy/DEPLOY.md) for deployment helpers and configuration. The hosted instance's inventory and runbooks are maintained separately by its operators.
