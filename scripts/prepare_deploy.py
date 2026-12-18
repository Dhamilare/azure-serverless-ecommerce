
import shutil
import sys
from pathlib import Path

# Resolve project root
ROOT = Path(__file__).resolve().parent.parent

# Shared package source
SHARED_SRC = ROOT / "shared" / "ecommerce_common"

# Microservices
SERVICES = [
    "catalog-service",
    "order-service",
    "payment-service",
    "notification-service",
]


def prepare_deployments():
    print("\nStarting microservice deployment preparation...\n")

    # Validate shared package
    if not SHARED_SRC.exists() or not SHARED_SRC.is_dir():
        raise FileNotFoundError(
            f"Shared package directory not found: {SHARED_SRC}"
        )

    successful_services = []

    for service in SERVICES:
        service_dir = ROOT / "services" / service
        target = service_dir / "ecommerce_common"

        print(f"Processing {service}...")

        # Validate service directory
        if not service_dir.exists() or not service_dir.is_dir():
            raise FileNotFoundError(
                f"Service directory not found: {service_dir}"
            )

        try:
            # Remove existing vendored package
            if target.exists():
                shutil.rmtree(target)
                print("  Removed existing ecommerce_common package.")

            # Copy shared package
            shutil.copytree(SHARED_SRC, target)

            # Verify copied package
            if not target.exists() or not target.is_dir():
                raise RuntimeError(
                    f"Package copy verification failed for {service}."
                )

            successful_services.append(service)

            print(
                f"  SUCCESS: ecommerce_common copied to "
                f"services/{service}/ecommerce_common\n"
            )

        except Exception as error:
            raise RuntimeError(
                f"Deployment preparation failed for {service}: {error}"
            ) from error

    print("=" * 60)
    print("DEPLOYMENT PREPARATION COMPLETED SUCCESSFULLY")
    print("=" * 60)

    print(f"\nServices prepared: {len(successful_services)}")

    for service in successful_services:
        print(f"  [OK] {service}")

    print("\nAll microservice folders are ready for deployment.")


if __name__ == "__main__":
    try:
        prepare_deployments()

    except Exception as error:
        print(f"\nERROR: {error}", file=sys.stderr)
        sys.exit(1)
