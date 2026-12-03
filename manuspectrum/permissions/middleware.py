"""Answer a refused shared-record permission with Arches' JSON error."""

import json

from arches.app.utils.permission_backend import group_required
from arches.app.utils.response import JSONErrorResponse

from manuspectrum.permissions.shared_records import (
    SharedRecordPermission,
    is_shared_pk,
)

PERMISSION_TAB_URL_NAME = "resource_permission_data"


class SharedRecordPermissionMiddleware:
    """Refuse shared-record permissions with a 403 the permission tab can show.

    Arches' ``handler403`` renders an HTML page, which the editor's JSON
    client cannot display, so a ``SharedRecordPermission`` becomes
    ``JSONErrorResponse(status=403)``. Any other exception is left to Django.

    Arches' ``apply_permissions`` removes the grants of each identity before it
    assigns the new ones, with no transaction. ``process_view`` therefore
    reads the POST of the permission tab (route ``resource_permission_data``;
    keys ``selectedInstances[*].resourceinstanceid`` and
    ``selectedIdentities[*].selectedPermissions``) and refuses it whole, before
    the view runs, when it asks for a permission on a shared record. It acts
    only for a caller the view's own ``group_required`` lets in; a malformed
    body is left to the view.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    @staticmethod
    def refusal(exception=None):
        exception = exception or SharedRecordPermission()
        return JSONErrorResponse(
            title=exception.title, message=exception.message, status=403
        )

    def process_view(self, request, view_func, view_args, view_kwargs):
        match = getattr(request, "resolver_match", None)
        if (
            request.method != "POST"
            or match is None
            or match.url_name != PERMISSION_TAB_URL_NAME
            or not group_required(request.user, "Resource Editor")
        ):
            return None
        if self.asks_a_permission_on_a_shared_record(request.body):
            return self.refusal()
        return None

    @staticmethod
    def asks_a_permission_on_a_shared_record(body):
        try:
            data = json.loads(body)
            instances = data["selectedInstances"]
            identities = data["selectedIdentities"]
            asks = any(identity["selectedPermissions"] for identity in identities)
            return asks and any(
                is_shared_pk(instance["resourceinstanceid"]) for instance in instances
            )
        except (ValueError, KeyError, TypeError):
            return False

    def process_exception(self, request, exception):
        if isinstance(exception, SharedRecordPermission):
            return self.refusal(exception)
        return None
