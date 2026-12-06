"""Capture de l'écran d'un joueur à la table, pour une étape échouée de la démo de recette (CDC Parcours, lot 1, PRS-17).

Lancé par scripts/recette-demo.py : en préprod dans le conteneur Playwright épinglé (`python3 /capture.py`, travail en
JSON sur l'entrée standard, PNG sur la sortie standard), en local par import de `screenshot`. Le joueur se connecte au
hub avec son mot de passe de compte de test, comme un navigateur (cookie HttpOnly), puis ouvre la table et y entre
par le consentement SSO : aucun jeton n'est posé dans la page.
"""
import json
import sys


def screenshot(job):
    """PNG de l'écran de jeu du joueur. `job` : hub, table, session, username, password ; en préprod `domain` et
    `map_to` (le Traefik de la préprod, joint sur son réseau, sans sortir du NAS)."""
    from playwright.sync_api import sync_playwright

    args = []
    if job.get('map_to'):
        args.append(f"--host-resolver-rules=MAP *.{job['domain']} {job['map_to']}")
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=args, chromium_sandbox=False)
        try:
            page = browser.new_context(viewport={'width': 390, 'height': 844}, locale='fr-FR').new_page()
            page.goto(job['hub'] + '/healthz')
            # Connexion depuis une page du hub : le cookie de session est posé dans le navigateur, comme à la main.
            status = page.evaluate("""async ([user, password]) => (await fetch('/api/v1/auth/login', {method: 'POST',
                credentials: 'include', headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({username: user, password: password})})).status""", [job['username'], job['password']])
            if status != 200:
                raise RuntimeError(f'connexion refusée : HTTP {status}')
            page.goto(f"{job['table']}/sessions/{job['session']}")
            join = page.get_by_role('button', name='Rejoindre la session')
            try:
                join.click(timeout=15000)
            except Exception:  # noqa: BLE001 - déjà entré : pas de consentement à donner
                pass
            page.wait_for_timeout(4000)  # le temps de recevoir l'état et les derniers événements
            return page.screenshot(full_page=True)
        finally:
            browser.close()


if __name__ == '__main__':
    try:
        sys.stdout.buffer.write(screenshot(json.loads(sys.stdin.read())))
    except Exception as error:  # noqa: BLE001 - une ligne, lue par la recette et rapportée (YVE-290)
        sys.exit(f"{type(error).__name__} : {(str(error).splitlines() or [''])[0][:300]}")
