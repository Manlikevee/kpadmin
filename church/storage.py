"""Local upload storage shared by the site's uploaded media fields."""
from django.core.files.storage import FileSystemStorage


class MediaStorage(FileSystemStorage):
    """Use MEDIA_ROOT and MEDIA_URL so dev and cPanel paths come from settings."""


# Existing migrations import this historical class name. Keep the alias so
# databases can replay those migrations without needing Cloudinary at runtime.
StoryMediaCloudinaryStorage = MediaStorage
