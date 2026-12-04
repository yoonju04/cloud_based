.PHONY: install test demo web

install:
	python3 -m pip install -e ".[dev,demo]"
	cd apps/web && npm install

test:
	python3 -m pytest -q

demo:
	bash scripts/demo.sh

web:
	cd apps/web && npm run dev
