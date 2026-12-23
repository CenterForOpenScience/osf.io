import logging

from .node import AbstractNode
from osf.exceptions import NodeStateError


logger = logging.getLogger(__name__)


class DraftNode(AbstractNode):
    """
    DraftNode class: Instance of AbstractNode(TypedModel). All things that inherit
    from AbstractNode will appear in the same table and will be differentiated by the `type` column.

    DraftNodes are created as part of the registration process when a previous Node does not exist.  It is a
    holding tank primarily for file storage.  Upon finalizing the registration, the DraftNode is converted into
    a Node.

    DraftNodes are hidden. They are not accessible in search, and they are not public.
    """

    def set_privacy(self, permissions, *args, **kwargs):
        raise NodeStateError('You may not set privacy for a DraftNode.')

    # Overrides AbstractNode.update_search
    def update_search(self):
        """
        In the off-chance a DraftNode gets turned public, ensure it doesn't get sent to search
        """
        return

    def can_view(self, auth):
        return self.registered_draft.first().can_view(auth)

    def can_edit(self, auth=None, user=None):
        return self.registered_draft.first().can_edit(auth, user)

    def register_node(self, schema, auth, draft_registration, parent=None, child_ids=None, provider=None, manual_guid=None):
        """Converts the DraftNode to a Node, copies editable fields from the DraftRegistration back to the Node,
         and then registers the Node

        :param schema: Schema object
        :param auth: All the auth information including user, API key.
        :param data: Form data
        :param parent Node: parent registration of registration to be created
        :param provider RegistrationProvider: provider to submit the registration to
        """
        # Copies editable fields from the DraftRegistration back to the Node
        self.copy_editable_fields(draft_registration, save=True)
        return AbstractNode.register_node(self, schema, auth, draft_registration, parent=parent, child_ids=child_ids,
                                        provider=provider, manual_guid=manual_guid)
