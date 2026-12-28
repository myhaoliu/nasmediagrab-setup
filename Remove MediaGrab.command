#!/bin/bash
# Double-click me on a Mac. Takes MediaGrab's programs off the NAS. Your movies and shows stay.
exec bash "$(dirname "$0")/Set Up NAS.command" remove
