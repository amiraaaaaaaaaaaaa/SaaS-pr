from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
import helpers

VENDOR_STATICFILES = {
    "flowbite.min.css": "https://cdnjs.cloudflare.com/ajax/libs/flowbite/2.3.0/flowbite.min.css",
    "flowbite.min.js": "https://cdnjs.cloudflare.com/ajax/libs/flowbite/2.3.0/flowbite.min.js",
    "flowbite.min.js.map": "https://cdnjs.cloudflare.com/ajax/libs/flowbite/2.3.0/flowbite.min.js.map",
}


class Command(BaseCommand):
    def handle(self, *args, **options):
        self.stdout.write("Downloading vendor static files...")
        completed_urls = []

        # getting path for settings.py
        vendor_dir = getattr(settings, "STATICFILES_VENDOR_DIR")

        for name, url in VENDOR_STATICFILES.items():
            out_path = vendor_dir / name
            dl_success = helpers.download_to_local(url, out_path)

            if dl_success:
                completed_urls.append(url)
                print(f"Downloaded: {name}")
            else:
                self.stdout.write(
                    self.style.ERROR(f"Failed to download {url}")
                )

        if set(completed_urls) == set(VENDOR_STATICFILES.values()):
            self.stdout.write(
                self.style.SUCCESS("Successfully updated all vendor files!")
            )
        else:
            # Stop a Docker build here instead of deploying a site without CSS.
            raise CommandError("Some files were not downloaded.")