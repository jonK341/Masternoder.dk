import sys
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils.text import slugify

from mn2_shop.models import Product, ProductCategory


def _legacy_products():
    repository_root = Path(__file__).resolve().parents[4]
    sys.path.insert(0, str(repository_root))
    try:
        from backend.services.shop_catalog_seed import build_seed_shop_items
    except ImportError as exc:
        raise CommandError("Could not load the legacy shop seed catalog.") from exc

    products = [
        {"source": "seed", "category": item.get("category") or "Other", "record": item}
        for item in build_seed_shop_items()
    ]

    config_path = repository_root / "data" / "monetization_config.json"
    try:
        import json

        config = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CommandError(f"Could not read legacy monetization config: {config_path}") from exc

    for key, category in (
        ("digital_goods", "Digital Goods"),
        ("content_bundles", "Content Bundles"),
        ("mn2_services", "MN2 Services"),
    ):
        for record in config.get(key, []):
            products.append({"source": key, "category": category, "record": record})
    return products


def _record_is_physical(record):
    kind = str(record.get("product_type") or record.get("type") or "").lower()
    delivery = str(record.get("delivery") or "").lower()
    return kind == "physical" or delivery in {"physical", "shipped", "shipping"}


class Command(BaseCommand):
    help = "Import the legacy shop seed and configured offers without converting legacy prices."

    def handle(self, *args, **options):
        source_products = _legacy_products()
        seen_ids = set()
        imported = 0
        updated = 0

        with transaction.atomic():
            for entry in source_products:
                record = entry["record"]
                raw_id = str(record.get("id") or "").strip()
                name = str(record.get("name") or "").strip()
                if not raw_id or not name:
                    continue
                legacy_id = raw_id
                suffix = 2
                while legacy_id in seen_ids:
                    legacy_id = f"{entry['source']}:{raw_id}:{suffix}"
                    suffix += 1
                seen_ids.add(legacy_id)

                category_name = str(entry["category"]).replace("_", " ").strip().title()
                category_slug = slugify(category_name)[:100] or "other"
                category, _ = ProductCategory.objects.get_or_create(
                    slug=category_slug,
                    defaults={"name": category_name},
                )
                product_slug = slugify(legacy_id)[:180] or f"legacy-{imported + updated + 1}"
                price_fields = {
                    key: value
                    for key, value in record.items()
                    if any(part in key.lower() for part in ("price", "cost", "currency", "payment_rail"))
                }
                defaults = {
                    "slug": product_slug,
                    "name": name[:200],
                    "description": str(record.get("description") or record.get("short_description") or ""),
                    "category": category,
                    "product_type": (
                        Product.ProductType.PHYSICAL
                        if _record_is_physical(record)
                        else Product.ProductType.DIGITAL
                    ),
                    "icon": str(record.get("icon") or "")[:16],
                    "price_points": None,
                    "legacy_price": price_fields,
                    "delivery_metadata": {"source": entry["source"], "source_record": record},
                }
                product, created = Product.objects.get_or_create(
                    legacy_id=legacy_id,
                    defaults=defaults,
                )
                if created:
                    imported += 1
                    continue

                for field in (
                    "name",
                    "description",
                    "category",
                    "icon",
                    "legacy_price",
                    "delivery_metadata",
                ):
                    setattr(product, field, defaults[field])
                product.save(
                    update_fields=(
                        "name",
                        "description",
                        "category",
                        "icon",
                        "legacy_price",
                        "delivery_metadata",
                        "updated_at",
                    )
                )
                updated += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Legacy catalog import complete: {imported} created, {updated} updated. "
                "Legacy prices preserved; existing point prices and admin settings retained."
            )
        )
