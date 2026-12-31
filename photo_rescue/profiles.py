"""Where photos live on a device. To support a new location, add a Profile here."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Profile:
    name: str
    root: str  # absolute path as seen over AFC, i.e. relative to /var/mobile/Media
    description: str
    tested_on: str = ""  # empty: never confirmed on real hardware


PROFILES = {
    profile.name: profile
    for profile in (
        Profile(
            "synced",
            "/PhotoData/Sync",
            "photos synced from a computer with iTunes",
            tested_on="iPod Touch 3G, iOS 5.1.1",
        ),
        Profile("camera", "/DCIM", "photos and videos taken or saved on the device"),
    )
}
