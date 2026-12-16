import { Eye, KeyRound, LogOut, MoreHorizontal, Pencil, UserCheck, UserX } from "lucide-react";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";

const items = [
  { key: "view", label: "View details", icon: Eye },
  { key: "edit", label: "Edit", icon: Pencil },
  { key: "reset-password", label: "Reset password", icon: KeyRound },
  { key: "deactivate", label: "Deactivate account", icon: UserX },
  { key: "activate", label: "Activate account", icon: UserCheck },
  { key: "revoke-sessions", label: "Revoke sessions", icon: LogOut },
] as const;

export type AccountMenuActions = Partial<Record<typeof items[number]["key"], () => void>>;

export function AccountActionsMenu({ username, status, actions }: {
  username: string;
  status: string;
  actions: AccountMenuActions;
}) {
  return <DropdownMenu>
    <DropdownMenuTrigger asChild>
      <Button size="icon" variant="outline" aria-label={`Actions for ${username}`}><MoreHorizontal /></Button>
    </DropdownMenuTrigger>
    <DropdownMenuContent align="end">
      {items.map(({ key, label, icon: Icon }) => {
        const onSelect = actions[key];
        return onSelect && <DropdownMenuItem key={key} onSelect={onSelect}>
          <Icon aria-hidden="true" />
          {key === "activate" && status === "INACTIVE" ? "Reactivate account" : label}
        </DropdownMenuItem>;
      })}
    </DropdownMenuContent>
  </DropdownMenu>;
}
