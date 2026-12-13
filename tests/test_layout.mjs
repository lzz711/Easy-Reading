import test from 'node:test';
import assert from 'node:assert/strict';
import {fitWidths,DEFAULT_WIDTHS,DOCKED_SIDE_MIN_WIDTH} from '../frontend/layout.js';

test('the docked right pane preserves usable space in both columns',()=>{
  for(const width of [DOCKED_SIDE_MIN_WIDTH,1000,1001,1024,1280,1440,1920]) {
    for(const preferences of [DEFAULT_WIDTHS,{nav:9999,original:9999,evidence:9999},{nav:-1,original:-1,evidence:-1}]) {
      const fit=fitWidths(preferences,width,true);
      const main=width-fit.nav-fit.original;
      assert.ok(main>=360,`reading space at ${width}: ${main}`);
      assert.ok(fit.original>=320);
      assert.ok(fit.evidence<=Math.min(800,width-24));
    }
  }
});
test('shrinking the window does not mutate preferred widths',()=>{
  const preferences={nav:360,original:700,evidence:500};
  const before={...preferences};
  fitWidths(preferences,1024,true);
  assert.deepEqual(preferences,before);
  assert.deepEqual(fitWidths(preferences,1920,true),before);
});
test('mobile hides the navigation track and gives the right pane the full width',()=>{
  for(const width of [375,518,700]) {
    const fit=fitWidths(DEFAULT_WIDTHS,width,true);
    assert.equal(fit.nav,0);
    assert.equal(fit.original,width);
  }
});
test('narrow tablets use a bounded overlay even with a wide saved preference',()=>{
  const width=DOCKED_SIDE_MIN_WIDTH-1;
  const fit=fitWidths({...DEFAULT_WIDTHS,original:700},width,true);
  assert.equal(fit.nav,0);
  assert.equal(fit.original,DEFAULT_WIDTHS.original);
});
