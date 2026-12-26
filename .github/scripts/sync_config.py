#!/usr/bin/env python3
"""Generate client configurations from sync_config.txt and Surge/Profile.conf.

Implementation lives in config_sync/ and client templates in templates/.
"""
from config_sync.pipeline import main

if __name__ == "__main__":
    main()
