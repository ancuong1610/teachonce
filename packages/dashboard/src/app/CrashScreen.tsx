import { Button, Surface } from "@/components/ui";

export function CrashScreen() {
  return (
    <main
      style={{
        display: "flex",
        justifyContent: "center",
        alignItems: "center",
        minHeight: "100vh",
        padding: "24px",
      }}
    >
      <Surface padding="lg">
        <h1>Something went wrong on this page</h1>
        <p>Your workflows are saved. Reload the page to carry on.</p>
        <div style={{ marginTop: "16px" }}>
          <Button type="button" variant="primary" size="md" onClick={() => window.location.reload()}>
            Reload
          </Button>
        </div>
      </Surface>
    </main>
  );
}
