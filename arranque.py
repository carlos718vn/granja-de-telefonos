"""Arranque de la Granja: instala el motor la primera vez y abre la ventana."""
from __future__ import annotations

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent


def main() -> int:
    # Primero: actualización automática (tus teléfonos no se tocan)
    try:
        import actualizador
        if actualizador.revisar_y_actualizar():
            import os
            os.execv(sys.executable, [sys.executable, __file__])
    except Exception:
        pass
    import nucleo
    if not nucleo.motor_instalado():
        import setup
        codigo = setup.main()
        if codigo != 0:
            print()
            input("Pulsa Enter para cerrar...")
            return codigo
    import servidor
    servidor.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
