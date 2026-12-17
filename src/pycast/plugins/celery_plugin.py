"""Built-in Celery plugin mapping async task dispatch to Rust Lapin (AMQP) + Tokio."""


class CeleryPlugin:
    """Translates Celery task dispatch (.delay) to native Rust AMQP via lapin."""

    @property
    def name(self) -> str:
        """Return plugin name."""
        return "celery"

    @property
    def handled_modules(self) -> frozenset[str]:
        """Unlock celery imports."""
        return frozenset({"celery"})

    def cargo_dependencies(self) -> dict[str, str]:
        """Require native Rust AMQP client lapin."""
        return {"lapin": '"2"'}

    def rust_imports(self) -> tuple[str, ...]:
        """No extra top-level imports required."""
        return ()

    def rust_helpers(self) -> str:
        """Emit AMQP task publish helper using lapin."""
        return (
            "pub async fn pycast_celery_publish(\n"
            "    queue: String,\n"
            "    payload_json: String,\n"
            ") -> Result<(), AppError> {\n"
            '    let broker = std::env::var("CELERY_BROKER_URL")\n'
            '        .unwrap_or_else(|_| "amqp://127.0.0.1:5672/%2f".to_string());\n'
            "    let conn = lapin::Connection::connect(\n"
            "        &broker,\n"
            "        lapin::ConnectionProperties::default(),\n"
            "    )\n"
            "    .await\n"
            "    .map_err(|e| AppError::new(StatusCode::BAD_GATEWAY, e.to_string()))?;\n"
            "    let channel = conn\n"
            "        .create_channel()\n"
            "        .await\n"
            "        .map_err(|e| AppError::new(StatusCode::BAD_GATEWAY, e.to_string()))?;\n"
            "    channel\n"
            "        .basic_publish(\n"
            '            "",\n'
            "            &queue,\n"
            "            lapin::options::BasicPublishOptions::default(),\n"
            "            payload_json.as_bytes(),\n"
            "            lapin::BasicProperties::default(),\n"
            "        )\n"
            "        .await\n"
            "        .map_err(|e| AppError::new(StatusCode::BAD_GATEWAY, e.to_string()))?;\n"
            "    Ok(())\n"
            "}"
        )

    def map_type(self, type_name: str) -> str | None:
        """Map CeleryTask marker type."""
        if type_name == "CeleryTask":
            return "String"
        return None

    def map_call(self, callee: str, args: list[str]) -> str | None:
        """Translate celery.send_task(queue, payload) to pycast_celery_publish."""
        if callee == "celery.send_task" and len(args) == 2:
            return f"pycast_celery_publish({args[0]}, {args[1]}).await?"
        return None

    def map_method_call(
        self,
        receiver: str,
        receiver_type: str | None,
        method: str,
        args: list[str],
    ) -> str | None:
        """Translate task.delay(payload) to pycast_celery_publish."""
        if method == "delay" and len(args) == 1:
            return f'pycast_celery_publish("{receiver}".to_string(), {args[0]}).await?'
        return None
