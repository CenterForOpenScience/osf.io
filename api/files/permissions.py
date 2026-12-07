from rest_framework import permissions

from api.base.utils import get_user_auth
from osf.models import BaseFileNode
from api.preprints.permissions import PreprintPublishedOrAdmin
from osf.utils.workflows import DefaultStates


class OsfStorageOrReadOnly(permissions.BasePermission):
    def has_object_permission(self, request, view, obj):
        assert isinstance(obj, BaseFileNode), f'obj must be a BaseFileNode, got {obj}'
        return request.method in permissions.SAFE_METHODS or obj.provider == 'osfstorage'


class IsPreprintFile(PreprintPublishedOrAdmin):
    def has_object_permission(self, request, view, obj):
        assert isinstance(obj, BaseFileNode), f'obj must be a BaseFileNode, got {obj}'
        if (hasattr(obj.target, 'primary_file') and obj.target.primary_file == obj):
            if request.method == 'DELETE' and obj.target.machine_state != DefaultStates.INITIAL.value:
                return False

            if obj.target.is_retracted and request.method in permissions.SAFE_METHODS:
                return obj.target.can_view_files(get_user_auth(request))

            # If object is a primary_file on a preprint, need PreprintPublishedOrAdmin permissions to view
            return super().has_object_permission(request, view, obj.target)

        return True
