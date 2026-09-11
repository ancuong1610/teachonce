import { Icon } from "@teachonce/shared";
import { sandboxPeople } from "@/mocks";
import styles from "./SandboxBrowser.module.css";

export function SandboxBrowser({ url }: { url: string }) {
  return (
    <div className={styles.browser}>
      <div className={styles.chrome}>
        <span className={styles.dots} aria-hidden="true">
          <i />
          <i />
          <i />
        </span>
        <span className={styles.url}>
          <Icon name="lock" size={12} />
          {url}
        </span>
        <Icon name="refresh" size={14} className={styles.reload} />
      </div>

      <div className={styles.app}>
        <aside className={styles.nav}>
          <span className={styles.logo}>
            <span className={styles.logoMark} aria-hidden="true" />
            Orbit
          </span>
          <span className={styles.navItem}>
            <Icon name="table" size={15} /> Overview
          </span>
          <span className={`${styles.navItem} ${styles.navActive}`}>
            <Icon name="user-plus" size={15} /> People
          </span>
          <span className={styles.navItem}>
            <Icon name="image" size={15} /> Projects
          </span>
          <span className={styles.navItem}>
            <Icon name="info" size={15} /> Settings
          </span>
        </aside>

        <div className={styles.main}>
          <div className={styles.crumbs}>People / Member directory</div>
          <div className={styles.mainHead}>
            <h4>Member directory</h4>
            <span className={styles.addBtn}>
              <Icon name="plus" size={14} /> Add member
              <span className={styles.badge}>2</span>
            </span>
          </div>

          <div className={styles.table}>
            <div className={`${styles.tr} ${styles.th}`}>
              <span>Name</span>
              <span>Role</span>
              <span>Status</span>
              <span />
            </div>
            {sandboxPeople.map((p) => (
              <div className={styles.tr} key={p.name}>
                <span className={styles.person}>
                  <span className={`${styles.avatar} ${p.testUser ? styles.avatarTest : ""}`}>
                    {p.testUser ? <Icon name="user-plus" size={13} /> : p.initials}
                  </span>
                  {p.name}
                </span>
                <span>{p.role}</span>
                <span>
                  <span
                    className={`${styles.activePill} ${p.status === "Sandbox" ? styles.sandboxPill : ""}`}
                  >
                    {p.status}
                  </span>
                </span>
                <span className={styles.rowMenu}>
                  <Icon name="ellipsis" size={16} />
                </span>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
