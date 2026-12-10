//! cosmic-applet-ai: the system AI agent in the COSMIC panel. Chat with the
//! agent (goose serve, over ACP) and answer its approval questions.
//! `cosmic-applet-ai --check [QUESTION]` tests the connection without a panel.
//! The ACP secret is readable by the group ai-users, see docs/agent.md.

mod acp;
mod app;
mod config;
mod health;

fn main() -> cosmic::iced::Result {
    tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env()
                .unwrap_or_else(|_| tracing_subscriber::EnvFilter::new("warn")),
        )
        .init();
    let mut args = std::env::args().skip(1);
    if args.next().as_deref() == Some("--check") {
        let question: Vec<String> = args.collect();
        let question = (!question.is_empty()).then(|| question.join(" "));
        let runtime = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .expect("tokio runtime");
        std::process::exit(runtime.block_on(acp::check(question)));
    }
    cosmic::applet::run::<app::AiApplet>(())
}
