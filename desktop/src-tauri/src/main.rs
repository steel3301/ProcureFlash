use tauri::Manager;

fn main() {
    tauri::Builder::default()
        .setup(|app| {
            let window = app.get_window("main").unwrap();
            
            // Set window title
            window.set_title("ProcureFlash (VouchFlow)").unwrap();
            
            // Enable devtools in debug mode
            #[cfg(debug_assertions)]
            {
                window.open_devtools();
            }
            
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            greet,
            check_api_health,
            audit_document,
            get_session_history,
            export_audit,
        ])
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}

#[tauri::command]
fn greet(name: &str) -> String {
    format!("Hello, {}! Welcome to ProcureFlash (VouchFlow)", name)
}

#[tauri::command]
async fn check_api_health() -> Result<serde_json::Value, String> {
    let client = reqwest::Client::new();
    match client.get("http://localhost:8000/health/ready").send().await {
        Ok(response) => {
            match response.json::<serde_json::Value>().await {
                Ok(json) => Ok(json),
                Err(e) => Err(format!("Failed to parse health response: {}", e)),
            }
        }
        Err(e) => Err(format!("API server not reachable: {}", e)),
    }
}

#[tauri::command]
async fn audit_document(document_text: String, doc_type: Option<String>) -> Result<serde_json::Value, String> {
    let client = reqwest::Client::new();
    let mut payload = serde_json::json!({
        "document_text": document_text,
    });
    if let Some(dt) = doc_type {
        payload["doc_type"] = serde_json::Value::String(dt);
    }
    
    match client
        .post("http://localhost:8000/api/v1/sessions/1/rounds")
        .json(&payload)
        .send()
        .await
    {
        Ok(response) => {
            match response.json::<serde_json::Value>().await {
                Ok(json) => Ok(json),
                Err(e) => Err(format!("Failed to parse audit response: {}", e)),
            }
        }
        Err(e) => Err(format!("Audit request failed: {}", e)),
    }
}

#[tauri::command]
async fn get_session_history(session_id: i32) -> Result<serde_json::Value, String> {
    let client = reqwest::Client::new();
    match client
        .get(&format!("http://localhost:8000/api/v1/sessions/{}", session_id))
        .send()
        .await
    {
        Ok(response) => {
            match response.json::<serde_json::Value>().await {
                Ok(json) => Ok(json),
                Err(e) => Err(format!("Failed to parse session response: {}", e)),
            }
        }
        Err(e) => Err(format!("Session request failed: {}", e)),
    }
}

#[tauri::command]
async fn export_audit(session_id: i32, format: String) -> Result<serde_json::Value, String> {
    let client = reqwest::Client::new();
    match client
        .post(&format!("http://localhost:8000/api/v1/sessions/{}/export", session_id))
        .json(&serde_json::json!({ "format": format }))
        .send()
        .await
    {
        Ok(response) => {
            match response.json::<serde_json::Value>().await {
                Ok(json) => Ok(json),
                Err(e) => Err(format!("Failed to parse export response: {}", e)),
            }
        }
        Err(e) => Err(format!("Export request failed: {}", e)),
    }
}