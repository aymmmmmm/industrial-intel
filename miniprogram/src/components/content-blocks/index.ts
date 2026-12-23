import { Tap } from "../../lib/types";
Component({
  properties: {
    blocks: { type: Array, value: [] as unknown[] },
    /** 收起时显示的段数。 */
    first: { type: Number, value: 1 },
    label: String,
  },
  data: { open: false, none: [] as unknown[] },
  methods: {
    toggle() {
      this.setData({ open: !this.data.open });
    },
    cite(e: Tap) {
      const { id, no } = e.currentTarget.dataset;
      this.triggerEvent("cite", { id, no });
    },
  },
});
