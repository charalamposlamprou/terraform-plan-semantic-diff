emulator-up:
	@mkdir -p $(HOME)/.aws/emulator
	EMULATOR_UID=$$(id -u) EMULATOR_GID=$$(id -g) docker compose -f docker-compose.emulator.yml up -d --build

emulator-down:
	docker compose -f docker-compose.emulator.yml down

test-emulator:
	./tests/emulator/run.sh

.PHONY: emulator-up emulator-down test-emulator
