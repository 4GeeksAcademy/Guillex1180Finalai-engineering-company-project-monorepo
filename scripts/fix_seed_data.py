"""
Script de corrección: Poblar datos de inventario, proveedores, procesar outbox.
Uso: .venv/bin/python scripts/fix_seed_data.py
"""
from services.api.models import InventoryClient, SKU, StockEntry, StockExit, TelemetryEvent
from sqlmodel import Session, create_engine, select
from tinydb import TinyDB
import sys
import os
import json
import unicodedata
from datetime import datetime, timezone, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["TINYDB_PATH"] = os.path.join(
    os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "data/tinydb.json"
)


DATABASE_URL = "sqlite:///./data/trackflow_inventory.db"
engine = create_engine(DATABASE_URL, echo=False)


def seed_clients_skus_movements():
    """Poblar InventoryClient, SKU, StockEntry, StockExit."""
    print("=" * 60)
    print("1. POBLANDO CLIENTES, SKUs, MOVIMIENTOS")
    print("=" * 60)

    with Session(engine) as session:
        # ── Clients ──
        clients_data = [
            ("Zara", "zara"),
            ("H&M", "hm"),
            ("Uniqlo", "uniqlo"),
        ]
        for name, normalized in clients_data:
            existing = session.exec(
                select(InventoryClient).where(
                    InventoryClient.normalized_name == normalized)
            ).first()
            if not existing:
                c = InventoryClient(name=name, normalized_name=normalized)
                session.add(c)
                print(f"  + Client: {name}")
        session.commit()

        # Build client map
        client_map = {}
        for c in session.exec(select(InventoryClient)).all():
            norm = unicodedata.normalize("NFKC", c.name).strip().casefold()
            norm = " ".join(norm.split())
            client_map[norm] = c.id
        print(f"  Client map: {client_map}")

        # ── SKUs ──
        skus_data = [
            ("Camiseta basica algodon", "SKU-001", "Zara", "fashion", "ZGZ", 10),
            ("Pantalon vaquero slim", "SKU-002", "Zara", "fashion", "ZGZ", 5),
            ("Chaqueta impermeable", "SKU-003", "H&M", "fashion", "LA", 8),
            ("Auriculares Bluetooth", "SKU-004",
             "Uniqlo", "electronics", "LA", 15),
            ("Crema hidratante facial", "SKU-005",
             "Uniqlo", "cosmetics", "ZGZ", 20),
        ]
        for name, sku_code, client_name, category, warehouse, threshold in skus_data:
            existing = session.exec(
                select(SKU).where(SKU.sku == sku_code)
            ).first()
            if existing:
                print(f"  = SKU already exists: {sku_code}")
                continue

            norm = unicodedata.normalize(
                "NFKC", client_name).strip().casefold()
            norm = " ".join(norm.split())
            cid = client_map.get(norm)

            sku = SKU(
                name=name, sku=sku_code, client_name=client_name,
                client_id=cid, category=category, warehouse=warehouse,
                threshold_quantity=threshold,
            )
            session.add(sku)
            print(f"  + SKU: {sku_code} - {name} (client_id={cid})")
        session.commit()
        print("  SKUs OK")

        # ── Stock Entries ──
        now = datetime.now(timezone.utc)
        skus = {s.sku: s for s in session.exec(select(SKU)).all()}
        user_uuid = "1uhyY1dTaymGqlEJ7U_RU_c2"

        entries_data = [
            ("SKU-001", 500, "PO-2026-001", "ZGZ"),
            ("SKU-002", 300, "PO-2026-002", "ZGZ"),
            ("SKU-003", 200, "PO-2026-003", "LA"),
            ("SKU-004", 1000, "PO-2026-004", "LA"),
            ("SKU-005", 800, "PO-2026-005", "ZGZ"),
        ]
        for sku_code, qty, ref, wh in entries_data:
            sku = skus.get(sku_code)
            if not sku:
                print(f"  WARNING SKU not found: {sku_code}")
                continue
            entry = StockEntry(
                sku_id=sku.id, quantity=qty, reference=ref,
                warehouse=wh, created_at=now - timedelta(days=7),
                user_uuid=user_uuid,
            )
            session.add(entry)
            print(f"  + Entry: {sku_code} x{qty} -> {wh}")
        session.commit()

        # ── Stock Exits ──
        exits_data = [
            ("SKU-001", 50, "dispatch", "TRK-001", "ZGZ"),
            ("SKU-002", 20, "dispatch", "TRK-002", "ZGZ"),
            ("SKU-003", 30, "dispatch", "TRK-003", "LA"),
            ("SKU-004", 100, "dispatch", "TRK-004", "LA"),
            ("SKU-005", 40, "dispatch", "TRK-005", "ZGZ"),
            ("SKU-001", 5, "loss", None, "ZGZ"),
        ]
        for sku_code, qty, etype, trk, wh in exits_data:
            sku = skus.get(sku_code)
            if not sku:
                print(f"  WARNING SKU not found: {sku_code}")
                continue
            exit_rec = StockExit(
                sku_id=sku.id, quantity=qty, exit_type=etype,
                tracking_number=trk, warehouse=wh,
                created_at=now - timedelta(days=3),
                user_uuid=user_uuid,
            )
            session.add(exit_rec)
            print(f"  + Exit: {sku_code} x{qty} ({etype}) -> {wh}")
        session.commit()
        print("  Movimientos OK")


def seed_suppliers():
    """Poblar tabla suppliers en TinyDB."""
    print()
    print("=" * 60)
    print("2. POBLANDO PROVEEDORES (TinyDB)")
    print("=" * 60)

    db_path = os.environ["TINYDB_PATH"]
    with TinyDB(db_path) as db:
        suppliers_table = db.table("suppliers")
        suppliers_table.truncate()

        suppliers = [
            {
                "name": "FastShip Logistics",
                "country": "USA",
                "categories": ["carrier_last_mile", "carrier_international"],
                "rate_per_shipment": 12.50,
                "currency": "USD",
                "status": "active",
                "service_zone": "West Coast",
                "contact_email": "ops@fastship.example.com",
                "notes": "Preferred carrier for LA warehouse",
                "updated_at": datetime.now(timezone.utc).isoformat(),
            },
            {
                "name": "TransGlobe Shipping",
                "country": "Spain",
                "categories": ["carrier_international"],
                "rate_per_shipment": 8.75,
                "currency": "EUR",
                "status": "active",
                "service_zone": "EU Zone",
                "contact_email": "info@transglobe.example.es",
                "notes": None,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            },
            {
                "name": "PackMart Supplies",
                "country": "USA",
                "categories": ["packaging_materials", "warehouse_supplies"],
                "rate_per_shipment": 3.25,
                "currency": "USD",
                "status": "active",
                "service_zone": "Nationwide",
                "contact_email": "sales@packmart.example.com",
                "notes": "Bulk packaging supplier",
                "updated_at": datetime.now(timezone.utc).isoformat(),
            },
            {
                "name": "Logistica Zaragoza",
                "country": "Spain",
                "categories": ["carrier_last_mile", "reverse_logistics"],
                "rate_per_shipment": 5.50,
                "currency": "EUR",
                "status": "suspended",
                "service_zone": "Aragon",
                "contact_email": "admin@logistica-zgz.example.es",
                "notes": "Under review - performance issues",
                "updated_at": datetime.now(timezone.utc).isoformat(),
            },
            {
                "name": "CleanFacility Pro",
                "country": "Spain",
                "categories": ["cleaning_and_facilities"],
                "rate_per_shipment": 2.00,
                "currency": "EUR",
                "status": "active",
                "service_zone": "ZGZ Warehouse",
                "contact_email": None,
                "notes": "Monthly cleaning contract",
                "updated_at": datetime.now(timezone.utc).isoformat(),
            },
        ]

        for s in suppliers:
            suppliers_table.insert(s)
        print(f"  + {len(suppliers)} suppliers inserted")


def process_telemetry_outbox():
    """Marcar eventos de telemetria como processed."""
    print()
    print("=" * 60)
    print("3. PROCESANDO OUTBOX DE TELEMETRIA (pending -> processed)")
    print("=" * 60)

    with Session(engine) as session:
        pending = session.exec(
            select(TelemetryEvent).where(TelemetryEvent.status == "pending")
        ).all()
        print(f"  Eventos pendientes: {len(pending)}")

        processed = 0
        for evt in pending:
            evt.status = "processed"
            session.add(evt)
            processed += 1
        session.commit()
        print(f"  OK {processed} eventos marcados como 'processed'")

        still_pending = session.exec(
            select(TelemetryEvent).where(TelemetryEvent.status == "pending")
        ).all()
        print(f"  Aun pendientes: {len(still_pending)}")


def verify():
    """Verificar estado final de las tablas."""
    print()
    print("=" * 60)
    print("VERIFICACION FINAL")
    print("=" * 60)

    with Session(engine) as session:
        for model_cls, name in [
            (InventoryClient, "inventoryclient"),
            (SKU, "sku"),
            (StockEntry, "stockentry"),
            (StockExit, "stockexit"),
            (TelemetryEvent, "telemetryevent"),
        ]:
            count = len(session.exec(select(model_cls)).all())
            print(f"  {name}: {count} registros")

    with TinyDB(os.environ["TINYDB_PATH"]) as db:
        suppliers_count = len(db.table("suppliers").all())
        users_count = len(db.table("users").all())
        profiles_count = len(db.table("profiles").all())
        print(f"  suppliers (TinyDB): {suppliers_count}")
        print(f"  users (TinyDB): {users_count}")
        print(f"  profiles (TinyDB): {profiles_count}")


if __name__ == "__main__":
    seed_clients_skus_movements()
    seed_suppliers()
    process_telemetry_outbox()
    verify()
    print()
    print("=" * 60)
    print("CORRECCIONES COMPLETADAS")
    print("=" * 60)
    print("PENDIENTE: Editar SupplierResponse en services/api/models.py")
    print("PENDIENTE: Correccion de overfitting en modelo forecasting")
