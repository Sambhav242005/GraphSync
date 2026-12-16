import test from 'node:test';
import assert from 'node:assert/strict';
import {setTimeout as delay} from 'node:timers/promises';
import {pathToFileURL} from 'node:url';
import path from 'node:path';
const {default:pLimit}=await import(pathToFileURL(path.join(process.env.BENCH_REPO,'index.js')));

test('detached map shares capacity with direct jobs', async () => {
 const limit=pLimit(2); const detached=limit.map;
 let running=0; let maximum=0;
 const task=async(value,index=0)=>{running++;maximum=Math.max(maximum,running);await delay(8);running--;return value+index;};
 const direct=limit(task,10);
 const mapped=detached([20,30,40],task);
 assert.deepEqual(await Promise.all([direct,mapped]),[10,[20,31,42]]);
 assert.equal(maximum,2);
 assert.equal(limit.activeCount,0);
 assert.equal(limit.pendingCount,0);
});

test('map ignores an unrelated call-time receiver', async () => {
 const limit=pLimit(1);
 const output=await limit.map.call(()=>{throw new Error('foreign receiver invoked');},[5,6],(value,index)=>value*2+index);
 assert.deepEqual(output,[10,13]);
});
