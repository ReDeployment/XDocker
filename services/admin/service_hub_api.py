"""Authenticated integration of independently started applications."""
from flask import jsonify, request

from native_services import ServiceHub, ServiceError, probe_endpoint
from gateway_runtime import GatewayRuntime
from project_identity import identities, save_aliases
from project_groups import update_groups, suggestions
from registry_store import RegistryError
from service_binding_matches import binding_preview, grant_project_reads, project_services, read_host


def register_service_hub(app,state,audit,redactor,domains):
    hub=ServiceHub(state,adapter=app.config.get('SERVICE_HUB_ADAPTER'),probe=app.config.get('SERVICE_HUB_PROBE') or probe_endpoint,
        domains=domains,monitors=lambda:{r['id'] for r in app.extensions['resource_monitor'].listing()['apps']})
    gateway=GatewayRuntime(hub,**(app.config.get('SERVICE_HUB_GATEWAY_ADAPTER') or {}))
    app.extensions['service_hub']=hub;app.extensions['native_gateway']=gateway

    def failure(exc):return jsonify(error=str(exc) if isinstance(exc,(ServiceError,RegistryError)) else 'XD_SERVICE_STATE_UNAVAILABLE'),409

    @app.get('/api/service-hub')
    def hub_listing():
        try:
            value=hub.listing();value['native']=bool(app.config.get('NATIVE_MODE'))
            value['operations_enabled']=bool(app.config.get('NATIVE_MODE') and app.config.get('NATIVE_OPERATIONS_ENABLED'))
            terminal = app.extensions.get('terminal_available')
            value['project_terminal'] = bool(value['operations_enabled'] and terminal and terminal())
            value['batch_read_grants_available'] = True
            if request.args.get('links') == '1':
                value['identity'] = identities(app, detail=True)
                if request.args.get('assessment') == '1' and value['native']:
                    from project_health import assessment
                    value['assessment'] = assessment(state, value)
                if request.args.get('suggestions') == '1':
                    value['suggestions'] = suggestions(value['identity'], value['projects'])
            if request.args.get('project_services') == '1' or request.args.get('groups') == '1':
                value['org'] = identities(app).get('org')
            if request.args.get('project_services') == '1':
                runner = app.config.get('SERVICE_HUB_MATCH_RUNNER', read_host) if value['native'] else None
                value['project_services'] = project_services(value, runner)
            try:
                preview=gateway.preview();value['gateway']={k:v for k,v in preview.items() if k!='configuration'}
            except (OSError,ValueError) as exc:value['gateway']={'error':str(exc) if isinstance(exc,(ServiceError,RegistryError)) else 'XD_GATEWAY_PREVIEW_UNAVAILABLE'}
            return jsonify(value)
        except (OSError,ValueError,KeyError,TypeError) as exc:return failure(exc)

    @app.post('/api/service-hub/projects/<identifier>/follow-up')
    def project_follow_up(identifier):
        if not (app.config.get('NATIVE_MODE') and app.config.get('NATIVE_OPERATIONS_ENABLED')):
            return jsonify(error='当前只能查看整改进度'), 403
        from project_health import update_progress
        try:
            items = update_progress(hub, identifier, request.get_json())
        except (RegistryError, ServiceError, OSError) as exc:
            return failure(exc)
        except ValueError:
            return jsonify(error='进度或登记已变化，请刷新后核对项目和处理阶段。'), 409
        audit('project-follow-up', identifier, items[0]['stage'])
        return jsonify(items=items)

    @app.post('/api/service-hub/groups')
    def hub_groups():
        if not (app.config.get('NATIVE_MODE') and app.config.get('NATIVE_OPERATIONS_ENABLED')):
            return jsonify(error='当前只能查看项目组'), 403
        try:
            body = request.get_json()
            with hub.locked():
                key = update_groups(hub.store, body)
        except (RegistryError, ServiceError, OSError) as exc:
            return failure(exc)
        except ValueError as exc:
            return jsonify(error=str(exc)), 409
        audit('project-group.'+body['action'], key or 'projects',
              'members='+','.join(body.get('projects', [])) if 'projects' in body else 'success')
        return jsonify(ok=True, id=key)

    @app.post('/api/service-hub/projects/<identifier>/aliases')
    def hub_aliases(identifier):
        if not (app.config.get('NATIVE_MODE') and app.config.get('NATIVE_OPERATIONS_ENABLED')):
            return jsonify(error='当前只能查看项目关联'), 403
        try:
            with hub.locked():
                labels = save_aliases(hub.store, identifier, request.get_json())
        except (RegistryError, ServiceError, OSError) as exc:
            return failure(exc)
        except ValueError as exc:
            return jsonify(error=str(exc)), 409
        audit('service-project-aliases', identifier, ', '.join(labels) or '移除手动关联')
        return jsonify(aliases=labels)

    @app.post('/api/service-hub/projects')
    def hub_save():
        try:
            body = request.get_json()
            if isinstance(body, dict) and isinstance(body.get('id'), str) and body['id'] in identities(app, detail=True)['manual']:
                return jsonify(error='该标识已手动关联其他项目，请先到项目关联中解除。'), 409
            row=hub.save(body);audit('service-register',row['id'],'success')
            return jsonify(project=row,runtime_started=False)
        except (OSError,ValueError,KeyError,TypeError) as exc:return failure(exc)

    @app.post('/api/service-hub/entries')
    def hub_add_entry():
        try:
            body = request.get_json()
            row = hub.add_entry(body)
            audit('service-entry-register', row['domain'], 'success')
            return jsonify(entry=row), 201
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return failure(exc)

    @app.get('/api/service-hub/projects/<identifier>/merge-preview')
    def hub_merge_preview(identifier):
        try:
            return jsonify(hub.project_merge_preview(identifier, request.args.get('source'),
                                                  manual=request.args.get('manual') == '1'))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return failure(exc)

    @app.post('/api/service-hub/projects/<identifier>/merge')
    def hub_merge_projects(identifier):
        try:
            body = request.get_json()
            org = identities(app, detail=True)['org']
            source = body.get('source') if isinstance(body, dict) else None
            if isinstance(source, str) and (source in org['members'] or source in org['tags']):
                return jsonify(error='请先移出来源项目的项目组并清除标签，再合并登记。'), 409
            result = hub.merge_projects(identifier, body)
            audit('service-project-merge', body['source'] + ' → ' + identifier, 'success')
            return jsonify(result)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return failure(exc)

    @app.get('/api/service-hub/bindings/preview')
    def hub_binding_preview():
        try:
            runner = app.config.get('SERVICE_HUB_MATCH_RUNNER', read_host) if app.config.get('NATIVE_MODE') else None
            return jsonify(binding_preview(hub.listing(), runner))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return failure(exc)

    @app.post('/api/service-hub/read-grants/resolve', defaults={'bind_selected': True})
    @app.post('/api/service-hub/read-grants')
    @app.post('/api/service-hub/projects/<identifier>/read-grants')
    def hub_grant_read(identifier=None, bind_selected=False):
        try:
            if not (app.config.get('NATIVE_MODE') and app.config.get('NATIVE_OPERATIONS_ENABLED')):
                raise ServiceError('XD_SERVICE_OPERATIONS_DISABLED')
            body = request.get_json()
            if identifier is not None:
                if not isinstance(body, dict) or set(body) != {'scope', 'unit', 'revision', 'policy_sha256'}:
                    raise ServiceError('XD_SERVICE_GRANT_INVALID')
                entry = {key: body[key] for key in ('scope', 'unit', 'revision')}
                body = {'policy_sha256': body['policy_sha256'], 'grants': [{'project': identifier, **entry}]}
            grants = grant_project_reads(hub, body, app.config.get('SERVICE_HUB_MATCH_RUNNER', read_host),
                                         bind_selected=bind_selected)
            for grant in grants:
                audit('service-read-grant', '/'.join(grant[k] for k in ('project', 'scope', 'unit')), 'success')
                if bind_selected:
                    audit('service-bind', grant['project'] + '/' + grant['alias'], 'success')
            if identifier is not None:
                return jsonify(grant={k: v for k, v in grants[0].items() if k != 'project'}), 201
            return jsonify(grants=grants), 201
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return failure(exc)

    @app.post('/api/service-hub/bindings')
    def hub_bind_services():
        try:
            body=request.get_json()
            result=hub.bind_services(body)
            targets=', '.join(entry['project']+'/'+entry['alias'] for entry in body['bindings'])
            audit('service-bind',targets,'success')
            return jsonify(result)
        except (OSError,ValueError,KeyError,TypeError) as exc:return failure(exc)

    @app.post('/api/service-hub/projects/<identifier>/remove')
    def hub_remove(identifier):
        try:
            index = identities(app, detail=True)
            if identifier in index['org']['members'] or identifier in index['org']['tags']:
                return jsonify(error='请先移出项目组并清除标签，再移除项目登记。'), 409
            if identifier in index['manual'].values():
                return jsonify(error='此项目仍有关联的任务标识，请先到项目关联中解除。'), 409
            hub.remove(identifier,request.get_json());audit('service-unregister',identifier,'success')
            return jsonify(removed=True,gateway_apply_required=True,runtime_stopped=False)
        except (OSError,ValueError,KeyError,TypeError) as exc:return failure(exc)

    @app.post('/api/service-hub/projects/<identifier>/health')
    def hub_health(identifier):
        try:return jsonify(result=hub.health(identifier))
        except (OSError,ValueError,KeyError,TypeError) as exc:return failure(exc)

    @app.get('/api/service-hub/projects/<identifier>/status')
    @app.get('/api/service-hub/projects/<identifier>/services/<alias>/status')
    def hub_status(identifier,alias=None):
        try:return jsonify(result=hub.status(identifier,alias))
        except (OSError,ValueError,KeyError,TypeError) as exc:return failure(exc)

    @app.get('/api/service-hub/projects/<identifier>/logs')
    @app.get('/api/service-hub/projects/<identifier>/services/<alias>/logs')
    def hub_logs(identifier,alias=None):
        try:
            row,policy=hub.bound(identifier,alias)
            if row['service'] is None:raise ServiceError('XD_SERVICE_NOT_SUPERVISED')
            value=hub.adapter.logs(policy['services'][row['service']]);value['text']=redactor(value['text'])
            return jsonify(value)
        except (OSError,ValueError,KeyError,TypeError) as exc:return failure(exc)

    @app.post('/api/service-hub/projects/<identifier>/action')
    @app.post('/api/service-hub/projects/<identifier>/services/<alias>/action')
    def hub_action(identifier,alias=None):
        try:
            if not app.config.get('NATIVE_MODE') or not app.config.get('NATIVE_OPERATIONS_ENABLED'):raise ServiceError('XD_SERVICE_OPERATIONS_DISABLED')
            value=hub.action(identifier,request.get_json(),alias);audit('native-'+value['action'],identifier,value['state'])
            return jsonify(operation=value)
        except (OSError,ValueError,KeyError,TypeError) as exc:
            audit('native-operation',identifier,'unconfirmed')
            return failure(exc)

    @app.get('/api/service-hub/gateway/preview')
    def hub_preview():
        try:return jsonify(gateway.preview())
        except (OSError,ValueError,KeyError,TypeError) as exc:return failure(exc)

    @app.post('/api/service-hub/gateway/apply')
    def hub_apply():
        try:
            if not app.config.get('NATIVE_MODE') or not app.config.get('NATIVE_OPERATIONS_ENABLED'):raise ServiceError('XD_SERVICE_OPERATIONS_DISABLED')
            value=gateway.apply(request.get_json());audit('native-gateway','xdocker-gateway',value['state'])
            return jsonify(result=value)
        except (OSError,ValueError,KeyError,TypeError) as exc:
            audit('native-gateway','xdocker-gateway','unconfirmed')
            return failure(exc)
