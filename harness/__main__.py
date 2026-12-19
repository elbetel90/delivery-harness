import sys

from harness.export import main as export_main
from harness.guiderails.access import main as audit_main
from harness.guiderails.kill_cmd import main as kill_main
from harness.guiderails.secret_cmd import main as secret_main
from harness.stages.product import main as product_main


def main(argv):
    if not argv or argv[0] == "export":
        return export_main(argv)
    if argv[0] == "kill":
        return kill_main(argv[1:])
    if argv[0] == "secret":
        return secret_main(argv[1:])
    if argv[0] == "audit-access":
        return audit_main(argv[1:])
    if argv[0] == "product-build":
        return product_main(argv[1:])
    return export_main(argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
