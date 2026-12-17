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
        """Require jsonwebtoken, x509-parser, and base64 for full Apple X.509 JWS verification."""
        return {
            "base64": '"0.22"',
            "jsonwebtoken": '"9"',
            "x509-parser": '"0.16"',
        }

    def rust_imports(self) -> tuple[str, ...]:
        """No extra top-level imports required."""
        return ()

    def rust_helpers(self) -> str:
        """Emit full Apple X.509 root CA pinning, chain validation, and ES256 JWS check."""
        unauth = 'AppError::new(StatusCode::UNAUTHORIZED, "Invalid Apple JWS certificate chain")'
        return (
            "pub fn pycast_verify_apple_jws(\n"
            "    signed_payload: String,\n"
            "    apple_root_der_b64: String,\n"
            ") -> Result<String, AppError> {\n"
            "    use base64::Engine;\n"
            "    let header = jsonwebtoken::decode_header(&signed_payload)\n"
            f"        .map_err(|_| {unauth})?;\n"
            f"    let x5c = header.x5c.ok_or_else(|| {unauth})?;\n"
            "    if x5c.len() < 2 {\n"
            f"        return Err({unauth});\n"
            "    }\n"
            "    let expected_root = base64::engine::general_purpose::STANDARD\n"
            "        .decode(apple_root_der_b64.trim())\n"
            f"        .map_err(|_| {unauth})?;\n"
            "    let mut certs_der: Vec<Vec<u8>> = Vec::with_capacity(x5c.len());\n"
            "    for cert_b64 in &x5c {\n"
            "        let der = base64::engine::general_purpose::STANDARD\n"
            "            .decode(cert_b64.trim())\n"
            f"            .map_err(|_| {unauth})?;\n"
            "        certs_der.push(der);\n"
            "    }\n"
            "    if certs_der.last().map(|r| r.as_slice()) != Some(expected_root.as_slice()) {\n"
            f"        return Err({unauth});\n"
            "    }\n"
            "    let mut parsed_certs = Vec::with_capacity(certs_der.len());\n"
            "    for der in &certs_der {\n"
            "        let (_, cert) = x509_parser::parse_x509_certificate(der)\n"
            f"            .map_err(|_| {unauth})?;\n"
            "        if !cert.validity().is_valid() {\n"
            f"            return Err({unauth});\n"
            "        }\n"
            "        parsed_certs.push(cert);\n"
            "    }\n"
            "    for pair in parsed_certs.windows(2) {\n"
            "        if pair[0].issuer() != pair[1].subject() {\n"
            f"            return Err({unauth});\n"
            "        }\n"
            "        pair[0]\n"
            "            .verify_signature(Some(pair[1].public_key()))\n"
            f"            .map_err(|_| {unauth})?;\n"
            "    }\n"
            "    let leaf_spki = parsed_certs[0].public_key().raw;\n"
            "    let decoding_key = jsonwebtoken::DecodingKey::from_ec_der(leaf_spki);\n"
            "    let mut validation =\n"
            "        jsonwebtoken::Validation::new(jsonwebtoken::Algorithm::ES256);\n"
            "    validation.validate_exp = false;\n"
            "    let _ = jsonwebtoken::decode::<serde_json::Value>(\n"
            "        &signed_payload,\n"
            "        &decoding_key,\n"
            "        &validation,\n"
            "    )\n"
            f"    .map_err(|_| {unauth})?;\n"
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
