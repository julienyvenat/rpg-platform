"""VRAI service rpg-media de la recette (Python de rpg-media), avec la lecture du hub en HTTP local admise en développement.

`RECETTE_IMAGES_EN_ECHEC` (recette des messages d'erreur guidés) : chemin d'un fichier qui porte un nombre N ; les N
prochaines images du fournisseur factice échouent (`provider_unavailable`), comme un fournisseur d'images en panne.
"""
import os
import sys
from pathlib import Path

import uvicorn
from rpg_media.api.app import create_app
from rpg_media.core.membership import HubMembership
from rpg_media.core.observability import LOG_CONFIG
from rpg_media.providers.images import FakeImageProvider, ProviderError

failures = os.environ.get("RECETTE_IMAGES_EN_ECHEC")
if failures:
    generate = FakeImageProvider.generate

    async def failing(self, request):
        path = Path(failures)
        left = int(path.read_text() or 0) if path.exists() else 0
        if left > 0:
            path.write_text(str(left - 1))
            raise ProviderError("provider_unavailable")
        return await generate(self, request)
    FakeImageProvider.generate = failing

membership = HubMembership(os.environ["MEDIA_HUB_ORIGIN"], os.environ["MEDIA_HUB_TOKEN_FILE"], development=True)
uvicorn.run(create_app(membership=membership), host="127.0.0.1", port=int(sys.argv[1]), log_config=LOG_CONFIG,
            access_log=False)
