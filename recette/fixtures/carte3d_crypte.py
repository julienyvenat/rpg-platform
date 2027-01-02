"""Construit la crypte de la recette des cartes 3D (CDC « Décors et cartes de combat en 3D », lot 5) et l'exporte avec le kit.

C'est ce que ferait l'IA d'un créateur dans son Blender : aucun mur n'est dessiné, ils sont posés par script avec les noms du
guide. Lancé sous le module bpy (le kit de rpg-gm-agents doit être dans le PYTHONPATH) :

    PYTHONPATH=<rpg-gm-agents>/rpg_gm_agents python carte3d_crypte.py <dossier de sortie>

Crypte de 14 × 10 cases (1 case = 5 ft) : entrée au sud (porte), sarcophage au centre (calque fermé / ouvert), piège du MJ,
deux torches, et une chambre cachée à l'est derrière une porte secrète rendue comme un mur, avec le trésor du MJ.
"""
import sys

import bpy
import kit_carte3d as kit

CELL = 1.5
COLORS = {"sol": (0.5, 0.5, 0.47), "mur": (0.17, 0.16, 0.15), "bois": (0.45, 0.22, 0.08), "pierre": (0.62, 0.6, 0.55),
          "or": (0.95, 0.7, 0.05), "piege": (0.95, 0.02, 0.02)}


def material(name):
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    mat.diffuse_color = (*COLORS[name], 1)
    mat.use_nodes = True
    mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (*COLORS[name], 1)
    return mat


def box(name, x0, y0, x1, y1, z1, mat, z0=0.0, **props):
    bpy.ops.mesh.primitive_cube_add(size=2)
    ob = bpy.context.active_object
    ob.name = name
    ob.scale = (abs(x1 - x0) * CELL / 2, abs(y1 - y0) * CELL / 2, (z1 - z0) / 2)
    ob.location = ((x0 + x1) * CELL / 2, (y0 + y1) * CELL / 2, (z0 + z1) / 2)
    bpy.ops.object.transform_apply(scale=True)
    ob.data.materials.append(material(mat))
    for key, value in props.items():
        ob[key] = value
    return ob


def wall(name, x0, y0, x1, y1, mat="mur", **props):
    t = 0.1
    if y0 == y1:
        return box(name, x0, y0 - t, x1, y1 + t, 3.0, mat, **props)
    return box(name, x0 - t, y0, x1 + t, y1, 3.0, mat, **props)


def build():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    box("sol", 0, 0, 14, 10, 0.0, "sol", z0=-0.2)
    wall("wall:sud-o", 1, 1, 5, 1)
    wall("door:entree@closed", 5, 1, 6, 1, "bois")
    box("door:entree@open", 4.9, 1, 5.1, 2, 3.0, "bois")
    wall("wall:sud-e", 6, 1, 11, 1)
    wall("wall:ouest", 1, 1, 1, 9)
    wall("wall:nord", 1, 9, 11, 9)
    wall("wall:est-s", 11, 1, 11, 3)
    wall("wall:est-c1", 11, 3, 11, 4)
    secret_wall = wall("door:secrete@wall", 11, 4, 11, 5)
    secret_closed = wall("door:secrete@closed", 11, 4, 11, 5, "bois", secret=True, dc=15)
    secret_wall.parent, secret_wall.matrix_parent_inverse = secret_closed, secret_closed.matrix_world.inverted()
    box("door:secrete@open", 10, 3.9, 11, 4.1, 3.0, "bois")
    wall("wall:est-c2", 11, 5, 11, 6)
    wall("wall:est-n", 11, 6, 11, 9)
    wall("wall:cave-s", 11, 3, 13, 3)
    wall("wall:cave-e", 13, 3, 13, 6)
    wall("wall:cave-n", 11, 6, 13, 6)
    box("prop:sarcophage@closed", 5, 4, 7, 6, 0.9, "pierre", state="closed")
    box("prop:sarcophage@open", 5, 4, 7, 6.6, 0.5, "pierre")
    box("gm:piege", 3, 2, 4, 3, 0.05, "piege")
    tresor = box("gm:tresor", 12, 4.4, 12.6, 5, 0.45, "or", z0=0.0)
    for index, (x, y) in enumerate(((3, 6.5), (9, 3), (9, 7))):
        bpy.ops.mesh.primitive_cylinder_add(radius=0.35, depth=3, location=(x * CELL, y * CELL, 1.5))
        bpy.context.active_object.name = f"pilier-{index}"
        bpy.context.active_object.data.materials.append(material("mur"))
    for name, (x, y) in (("torche-ouest", (2, 2)), ("torche-est", (10, 8))):
        bpy.ops.object.light_add(type="POINT", location=(x * CELL, y * CELL, 2.0))
        torch = bpy.context.active_object
        torch.name = f"light:{name}"
        torch.data.color = (1.0, 0.8, 0.4)
        torch["bright"], torch["dim"] = 4, 8
    return tresor


if __name__ == "__main__":
    build()
    kit.main(["kit", "--", "--id", "map/crypte", "--nom-fr", "Crypte", "--nom-en", "Crypt", "--grille", "14x10",
              "--distance", "5", "--unite", "ft", "--px", "40", "--echantillons", "8", "--sortie", sys.argv[-1],
              "--droits", "--zip"])
