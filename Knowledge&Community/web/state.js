import { seedPosts, snapshot } from "./data.js";

const key = document.documentElement.hasAttribute("data-concept")
  ? "tang.community.concept.v1"
  : "tang.community.demo.v1";
function personal() {
  return {
    favorites: [],
    highlights: [],
    savedPosts: [],
    selected: [],
    filter: "全部",
    library: "收藏",
  };
}
function initial() {
  const tang = personal();
  tang.favorites.push("central-bank");
  tang.highlights.push({
    ...snapshot("cash"),
    id: "cash-note",
    note: "下次读财报时，把回款和账期一起看。",
  });
  return {
    theme: "dark",
    identity: "tang",
    people: { tang, lin: personal() },
    posts: structuredClone(seedPosts),
  };
}
function restore() {
  try {
    return JSON.parse(sessionStorage.getItem(key)) || initial();
  } catch {
    return initial();
  }
}
export const state = restore();
export const mine = () => state.people[state.identity];
export const save = () => sessionStorage.setItem(key, JSON.stringify(state));
export function toggle(list, value) {
  const index = list.indexOf(value);
  if (index < 0) list.push(value);
  else list.splice(index, 1);
}
export const now = () =>
  "今天 " +
  new Intl.DateTimeFormat("zh-CN", {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(Date.now());
