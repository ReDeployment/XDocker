FROM python:3.13-alpine3.22
WORKDIR /app
COPY requirements.txt .
RUN apk add --no-cache git openssh-client
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py config_env.py docker_api.py backups.py instances.py preflight.py backup_plans.py image_versions.py github_watch.py github_webhooks.py github_triage.py github_auth.py ./
COPY host_metrics.py gpu_metrics.py storage_metrics.py smart_sensors.py resource_monitor.py registry_store.py native_services.py gateway_runtime.py service_hub_api.py service_binding_matches.py native_runtime.py ./
COPY build_config.py temporary_resources.py temporary_scan.py directory_report.py directory_observations.py directory_rules.py temporary_scope.py temporary_watch.py temporary_tracking.py resource_leases.py reclaim.py retention.py review_access.py review_guard.py project_review.py powerx_evidence.py artifact_registry.py workstation.py project_identity.py project_groups.py project_health.py source_scope.py source_protection_api.py repository_activity.py sync_scan.py sync_runtime.py sync_store.py sync_agent.py code_sync.py code_sync_api.py ./
COPY workstation_paths.py system_updates.py ./
COPY process_probe.py process_occupancy.py directory_probe.py directory_coverage.py ./
COPY static ./static
ARG REVISION=development
ENV XDOCKER_REVISION=$REVISION PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
EXPOSE 8080
USER 1000:1000
CMD ["gunicorn", "--bind", "0.0.0.0:8080", "--workers", "1", "--threads", "4", "--timeout", "90", "app:create_app()"]
