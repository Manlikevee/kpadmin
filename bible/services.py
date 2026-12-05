"""Bible translation file operations shared by the dashboard and the mobile API."""
def replace_translation(translation, *, name, upload, user):
    """Swap in a new JSON file (and optionally rename) for an existing translation.

    The replacement is saved first. django-cleanup removes the previous local
    file after the model has been updated.
    """
    translation.name = name.strip().upper()
    translation.file = upload
    translation.size_in_bytes = upload.size
    translation.uploaded_by = user
    translation.save()
    return translation


def delete_translation(translation):
    """Delete the row; django-cleanup removes its stored file."""
    translation.delete()
