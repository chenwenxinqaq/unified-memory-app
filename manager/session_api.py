"""Same-origin POSTs for the personal workbench. Never take a filename to open."""
from http import HTTPStatus
import threading

import environment_scope
import session_access as access

ROUTES = frozenset("/api/sessions/" + action for action in ("change", "search", "read", "status", "index"))
_SLOTS = threading.BoundedSemaphore(2)
_INVALID = "请刷新页面后重新确认项目和查证范围。"


def _number(value):
    if not isinstance(value, str) or not value.isascii() or not value.isdigit() or len(value) > 2:
        raise access.SessionError(_INVALID)
    return int(value)


def dispatch(path, fields, home):
    action = path.rsplit("/", 1)[-1]
    if (path not in ROUTES or fields.get("library") != "primary"
            or fields.get("environment") != environment_scope.current_environment_id()):
        return HTTPStatus.FORBIDDEN, {"error": _INVALID}
    options = {k: v for k, v in fields.items()
               if k not in ("csrf", "environment", "library", "revision", "project")}
    project = fields.get("project", "")
    try:
        if action == "status":
            if options:
                raise access.SessionError(_INVALID)
            return HTTPStatus.OK, {"revision": access.status(home)["revision"]}
        revision = fields.get("revision", "")
        if action == "change":
            if not revision or options.get("confirm") != "1":
                raise access.SessionError(_INVALID)
            if (project == access.ALL and options.get("operation") == "remove-all"
                    and set(options) == {"confirm", "operation"}):
                state = access.change_all(remove=True, revision=revision, home=home)
            elif (project == access.ALL and options.get("operation") == "enable-all"
                  and options.get("allow_mcp") in ("0", "1") and options.get("include_future") == "1"
                  and set(options) == {"operation", "allow_mcp", "sources", "confirm", "exclusions", "include_future"}):
                state = access.change_all(options["sources"].split(","), revision=revision, home=home,
                                          excluded=options["exclusions"].splitlines(),
                                          allow_mcp=options["allow_mcp"] == "1")
            elif options.get("operation") == "remove" and set(options) == {"confirm", "operation"}:
                state = access.change(project, remove=True, revision=revision, home=home)
            elif (options.get("operation") in ("add", "save") and options.get("allow_mcp") in ("0", "1")
                  and set(options) == {"operation", "allow_mcp", "sources", "confirm"}):
                state = access.change(project, options["sources"].split(","), operation=options["operation"],
                                      allow_mcp=options["allow_mcp"] == "1", revision=revision, home=home)
            else:
                raise access.SessionError(_INVALID)
            return HTTPStatus.OK, state
        if revision != access.status(home)["revision"]:
            return HTTPStatus.CONFLICT, {"error": access.STALE}
        if not _SLOTS.acquire(blocking=False):
            return HTTPStatus.TOO_MANY_REQUESTS, {"error": "已有查证任务正在进行，请稍后再试。"}
        try:
            if action == "index":
                if project != access.ALL or options:
                    raise access.SessionError(_INVALID)
                import session_index
                return HTTPStatus.OK, session_index.refresh(home)
            import session_recall
            for name in ("limit", "before", "after"):
                if name in options:
                    options[name] = _number(options[name])
            if "follow_up" in options:
                if options["follow_up"] not in ("0", "1"):
                    raise access.SessionError(_INVALID)
                options["follow_up"] = options["follow_up"] == "1"
            data = session_recall.call(action, project, options, home=home)
            return HTTPStatus.OK, data
        finally:
            _SLOTS.release()
    except access.SessionError as exc:
        code = HTTPStatus.CONFLICT if str(exc) == access.STALE else HTTPStatus.BAD_REQUEST
        return code, {"error": str(exc)}
    except (OSError, ValueError, RuntimeError):
        return HTTPStatus.BAD_REQUEST, {"error": "查证未完成，请检查本机设置和文件权限。"}
