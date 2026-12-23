from io import StringIO

import pytest
from django.core.management import call_command

from osf.models import BaseFileNode
from osf_tests.factories import ProjectFactory


@pytest.mark.django_db
def test_clear_file_checkouts():
    project = ProjectFactory()
    root = project.get_addon('osfstorage').get_root()
    file = root.append_file('file.txt')
    deleted_file = root.append_file('deleted.txt')
    deleted_file.delete()
    file_nodes = BaseFileNode.objects.filter(pk__in=[file.pk, deleted_file.pk])
    file_nodes.update(checkout=project.creator)

    output = StringIO()
    call_command('clear_file_checkouts', '--dry-run', stdout=output)
    assert output.getvalue() == 'Checkout records: 2.\n'

    call_command('clear_file_checkouts', stdout=output)
    call_command('clear_file_checkouts', stdout=output)
    assert output.getvalue().splitlines()[-2:] == ['Cleared 2 checkout records.', 'Cleared 0 checkout records.']
    assert file_nodes.filter(checkout__isnull=True).count() == 2
