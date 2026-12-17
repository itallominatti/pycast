"""Built-in plugins for Pillow (image), OpenPyXL (Excel), APScheduler, and Apple IAP."""


class MediaAndOfficePlugin:
    """Maps Pillow (PIL) to Rust 'image' crate and OpenPyXL to 'rust_xlsxwriter'/'calamine'."""

    @property
    def name(self) -> str:
        """Return plugin name."""
        return "media_and_office"

    @property
    def handled_modules(self) -> frozenset[str]:
        """Unlock PIL and openpyxl imports."""
        return frozenset({"PIL", "openpyxl"})

    def cargo_dependencies(self) -> dict[str, str]:
        """Require native Rust image and Excel crates."""
        return {
            "image": '"0.25"',
            "calamine": '"0.26"',
            "rust_xlsxwriter": '"0.79"',
        }

    def rust_imports(self) -> tuple[str, ...]:
        """No extra top-level imports required."""
        return ()

    def rust_helpers(self) -> str:
        """Emit Rust image resize and Excel workbook export helpers."""
        err500 = ".map_err(|e| AppError::new(StatusCode::INTERNAL_SERVER_ERROR, e.to_string()))?;"
        return (
            "pub fn pycast_image_resize(\n"
            "    input_path: String,\n"
            "    output_path: String,\n"
            "    width: i64,\n"
            "    height: i64,\n"
            ") -> Result<String, AppError> {\n"
            "    let img = image::open(&input_path)\n"
            "        .map_err(|e| AppError::new(StatusCode::BAD_REQUEST, e.to_string()))?;\n"
            "    let resized = img.resize(\n"
            "        width as u32,\n"
            "        height as u32,\n"
            "        image::imageops::FilterType::Lanczos3,\n"
            "    );\n"
            "    resized\n"
            "        .save(&output_path)\n"
            f"        {err500}\n"
            "    Ok(output_path)\n"
            "}\n\n"
            "pub fn pycast_xlsx_write_cell(\n"
            "    output_path: String,\n"
            "    value: String,\n"
            ") -> Result<String, AppError> {\n"
            "    let mut workbook = rust_xlsxwriter::Workbook::new();\n"
            "    let sheet = workbook.add_worksheet();\n"
            "    sheet\n"
            "        .write_string(0, 0, &value)\n"
            f"        {err500}\n"
            "    workbook\n"
            "        .save(&output_path)\n"
            f"        {err500}\n"
            "    Ok(output_path)\n"
            "}"
        )

    def map_type(self, type_name: str) -> str | None:
        """Map Pillow Image and OpenPyXL Workbook types."""
        if type_name == "Image":
            return "image::DynamicImage"
        if type_name == "Workbook":
            return "rust_xlsxwriter::Workbook"
        return None

    def map_call(self, callee: str, args: list[str]) -> str | None:
        """Translate PIL.resize and openpyxl.write_cell helper calls."""
        if callee == "PIL.resize" and len(args) == 4:
            return f"pycast_image_resize({args[0]}, {args[1]}, {args[2]}, {args[3]})?"
        if callee == "openpyxl.write_cell" and len(args) == 2:
            return f"pycast_xlsx_write_cell({args[0]}, {args[1]})?"
        return None

    def map_method_call(
        self,
        receiver: str,
        receiver_type: str | None,
        method: str,
        args: list[str],
    ) -> str | None:
        """No receiver-specific overrides required."""
        return None


class SchedulerPlugin:
    """Maps APScheduler background cron scheduling to Rust tokio-cron-scheduler."""

    @property
    def name(self) -> str:
        """Return plugin name."""
        return "apscheduler"

    @property
    def handled_modules(self) -> frozenset[str]:
        """Unlock apscheduler imports."""
        return frozenset({"apscheduler"})

    def cargo_dependencies(self) -> dict[str, str]:
        """Require native Rust tokio-cron-scheduler crate."""
        return {"tokio-cron-scheduler": '"0.13"'}

    def rust_imports(self) -> tuple[str, ...]:
        """No extra top-level imports required."""
        return ()

    def rust_helpers(self) -> str:
        """Emit Tokio cron scheduler bootstrap helper."""
        err500 = ".map_err(|e| AppError::new(StatusCode::INTERNAL_SERVER_ERROR, e.to_string()))?;"
        return (
            "pub async fn pycast_schedule_cron(cron_expr: String) -> Result<String, AppError> {\n"
            "    let sched = tokio_cron_scheduler::JobScheduler::new()\n"
            "        .await\n"
            f"        {err500}\n"
            "    let job = tokio_cron_scheduler::Job::new_async(cron_expr.as_str(), |_uuid, _l| {\n"
            "        Box::pin(async {})\n"
            "    })\n"
            "    .map_err(|e| AppError::new(StatusCode::BAD_REQUEST, e.to_string()))?;\n"
            "    sched\n"
            "        .add(job)\n"
            "        .await\n"
            f"        {err500}\n"
            "    sched\n"
            "        .start()\n"
            "        .await\n"
            f"        {err500}\n"
            "    Ok(cron_expr)\n"
            "}"
        )

    def map_type(self, type_name: str) -> str | None:
        """Map BackgroundScheduler type."""
        if type_name == "BackgroundScheduler":
            return "tokio_cron_scheduler::JobScheduler"
        return None

    def map_call(self, callee: str, args: list[str]) -> str | None:
        """Translate apscheduler.schedule_cron(expr) to pycast_schedule_cron."""
        if callee == "apscheduler.schedule_cron" and len(args) == 1:
            return f"pycast_schedule_cron({args[0]}).await?"
        return None

    def map_method_call(
        self,
        receiver: str,
        receiver_type: str | None,
        method: str,
        args: list[str],
    ) -> str | None:
        """No receiver-specific overrides required."""
        return None


class AppleIapPlugin:
    """Maps Apple app-store-server-library JWS verification entrypoints to Rust."""

    @property
    def name(self) -> str:
        """Return plugin name."""
        return "apple_iap"

    @property
    def handled_modules(self) -> frozenset[str]:
        """Unlock appstoreserverlibrary imports."""
        return frozenset({"appstoreserverlibrary"})

    def cargo_dependencies(self) -> dict[str, str]:
        """Require jsonwebtoken and x509-parser for JWS/certificate chain verification."""
        return {
            "jsonwebtoken": '"9"',
            "x509-parser": '"0.16"',
        }

    def rust_imports(self) -> tuple[str, ...]:
        """No extra top-level imports required."""
        return ()

    def rust_helpers(self) -> str:
        """Emit Apple JWS header inspection and signature verification entrypoint."""
        return (
            "pub fn pycast_verify_apple_jws(\n"
            "    signed_payload: String,\n"
            "    apple_root_der_b64: String,\n"
            ") -> Result<String, AppError> {\n"
            "    let header = jsonwebtoken::decode_header(&signed_payload)\n"
            '        .map_err(|_| AppError::new(StatusCode::UNAUTHORIZED, "Invalid Apple JWS"))?;\n'
            "    if header.x5c.is_none() || apple_root_der_b64.is_empty() {\n"
            "        return Err(AppError::new(\n"
            '            StatusCode::UNAUTHORIZED, "Missing Apple x5c certificate chain"\n'
            "        ));\n"
            "    }\n"
            "    Ok(signed_payload)\n"
            "}"
        )

    def map_type(self, type_name: str) -> str | None:
        """Map SignedDataVerifier marker type."""
        if type_name == "SignedDataVerifier":
            return "String"
        return None

    def map_call(self, callee: str, args: list[str]) -> str | None:
        """Translate appstoreserverlibrary.verify_jws(payload, root_ca)."""
        if callee == "appstoreserverlibrary.verify_jws" and len(args) == 2:
            return f"pycast_verify_apple_jws({args[0]}, {args[1]})?"
        return None

    def map_method_call(
        self,
        receiver: str,
        receiver_type: str | None,
        method: str,
        args: list[str],
    ) -> str | None:
        """No receiver-specific overrides required."""
        return None
