"""VRAI service rpg-media de la recette (Python de rpg-media), avec la lecture du hub en HTTP local admise en développement."""
import os
import sys

import uvicorn
from rpg_media.api.app import create_app
from rpg_media.core.membership import HubMembership
from rpg_media.core.observability import LOG_CONFIG

membership = HubMembership(os.environ["MEDIA_HUB_ORIGIN"], os.environ["MEDIA_HUB_TOKEN_FILE"], development=True)
uvicorn.run(create_app(membership=membership), host="127.0.0.1", port=int(sys.argv[1]), log_config=LOG_CONFIG,
            access_log=False)
